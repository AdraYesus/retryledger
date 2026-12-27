"""Local SQLite ledger. Each call owns its transaction and closes its connection."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from sqlite3 import Connection
from uuid import UUID

from retryledger.domain.claims import OperationClaim, require_id, require_utc
from retryledger.domain.errors import OperationConflict, OperationError, ValidationError
from retryledger.domain.identity import OperationKey
from retryledger.domain.operation import Operation
from retryledger.domain.records import EventKind
from retryledger.domain.retry import RetryCheck
from retryledger.infrastructure.storage._database import Database
from retryledger.infrastructure.storage._snapshot import (
    Header,
    Row,
    Rows,
    encode,
    restore,
    scope,
    stamp,
)
from retryledger.ports.storage import (
    Action,
    Change,
    Finish,
    Ledger,
    Registration,
    Renew,
    Schedule,
    StaleSnapshot,
    Start,
    StorageIntegrityError,
)

_MARKERS = ",".join("?" for _ in range(len(Header._fields) + 1))
_INSERT = f"INSERT INTO operations VALUES ({_MARKERS})"
_MUTABLE = Header._fields[Header._fields.index("state") :]
_UPDATE = (
    "UPDATE operations SET "
    + ",".join(f"{column}=?" for column in _MUTABLE)
    + ",checksum=? WHERE operation_id=? AND checksum=?"
)


def _utc() -> datetime:
    return datetime.now(UTC)


def _read(db: Connection, oid: str) -> Operation | None:
    args = (oid,)
    record = db.execute("SELECT * FROM operations WHERE operation_id=?", args).fetchone()
    if record is None:
        return None
    intent = db.execute("SELECT * FROM operation_intents WHERE operation_id=?", args).fetchone()
    if intent is None:
        raise StorageIntegrityError("Missing operation intent")

    def related(table: str) -> tuple[Row, ...]:
        query = f"SELECT * FROM {table} WHERE operation_id=? ORDER BY sequence"
        return tuple(db.execute(query, args))

    rows = Rows(
        Header(*record[:-1]),
        intent,
        db.execute("SELECT * FROM operation_claims WHERE operation_id=?", args).fetchone(),
        related("operation_attempts"),
        related("reconciliation_attempts"),
        related("operation_events"),
        db.execute("SELECT * FROM provider_references WHERE operation_id=?", args).fetchone(),
    )
    return restore(rows, record[-1])


def _current(db: Connection, expected: Operation) -> Operation:
    if type(expected) is not Operation:
        raise ValidationError("Expected an operation")
    current = _read(db, expected.operation_id.hex)
    if current is None or current != expected:
        raise StaleSnapshot("Stale operation or lease")
    return current


def _find(db: Connection, key: OperationKey) -> Operation | None:
    if type(key) is not OperationKey:
        raise ValidationError("Expected a scoped key")
    record = db.execute(
        """SELECT operation_id FROM operations
           WHERE namespace=? AND provider=? AND account=? AND business_key=?""",
        scope(key),
    ).fetchone()
    return _read(db, record[0]) if record else None


def _attempt_delta(
    db: Connection, table: str, before: tuple[Row, ...], after: tuple[Row, ...]
) -> None:
    if after == before:
        return
    if len(after) > len(before):
        db.execute(f"INSERT INTO {table} VALUES (?,?,?,?,?)", after[-1])
    else:
        db.execute(
            f"UPDATE {table} SET details=? WHERE operation_id=? AND sequence=?",
            (after[-1][-1], after[-1][0], after[-1][1]),
        )


def _write(db: Connection, op: Operation, previous: Operation | None = None) -> None:
    rows = encode(op)
    oid = rows.header.operation_id
    start = 0
    if previous is None:
        db.execute(_INSERT, (*rows.header, rows.checksum()))
        db.execute("INSERT INTO operation_intents VALUES (?,?,?,?,?)", rows.intent)
    else:
        old = encode(previous)
        fields = tuple(getattr(rows.header, name) for name in _MUTABLE)
        update = db.execute(_UPDATE, (*fields, rows.checksum(), oid, old.checksum()))
        if update.rowcount != 1:
            raise StaleSnapshot("Operation changed")
        start = len(old.events)
        _attempt_delta(db, "operation_attempts", old.executions, rows.executions)
        _attempt_delta(db, "reconciliation_attempts", old.lookups, rows.lookups)
        if old.claim:
            db.execute("DELETE FROM operation_claims WHERE operation_id=?", (oid,))
        if rows.claim:
            db.execute("INSERT INTO operation_claims VALUES (?,?,?,?,?,?,?,?)", rows.claim)
        if rows.reference:
            db.execute("INSERT INTO provider_references VALUES (?,?)", rows.reference)
    db.executemany("INSERT INTO operation_events VALUES (?,?,?,?,?,?)", rows.events[start:])
    if _read(db, oid) != op:
        raise StorageIntegrityError("Operation did not round-trip")


def _transition(current: Operation, change: Change, now: datetime) -> Operation:
    if type(change) is Start:
        return current.start(
            kind=change.kind,
            claim_id=change.claim_id,
            worker_id=change.worker_id,
            attempt_id=change.attempt_id,
            expires_at=change.expires_at,
            check=change.check,
            now=now,
        )
    if type(change) is Renew:
        return current.renew(change.claim, now=now, expires_at=change.expires_at)
    if type(change) is Finish:
        return current.finish(
            change.claim,
            now=now,
            proof=change.proof,
            reference=change.reference,
            retry_after=change.retry_after,
        )
    if type(change) is Schedule:
        return current.schedule_retry(now=now, check=change.check)
    if change is Action.CANCEL:
        return current.cancel(now=now)
    if change is Action.REQUEST_REVIEW:
        return current.request_review(now=now)
    if change is Action.EXPIRE_RETRY:
        return current.expire_retry(now=now)
    if change is Action.EXPIRE and current.claim is not None:
        return current.expire(current.claim, now=now)
    raise OperationError("Unsupported change or missing claim")


class SQLiteLedger(Ledger):
    """Open an existing ledger or explicitly create a new file in a trusted directory.

    The injected UTC clock must be local and side-effect free. The host must suspend
    a restored database before allowing any workers to use it.
    """

    def __init__(
        self,
        path: Path,
        *,
        create: bool = False,
        timeout_ms: int = 2000,
        clock: Callable[[], datetime] = _utc,
    ) -> None:
        if type(create) is not bool or not callable(clock):
            raise ValidationError("Invalid ledger configuration")
        self._db = Database(path, timeout_ms, create=create)
        self._clock = clock

    def register(self, candidate: Operation) -> Registration:
        """The first registration wins. Duplicate policy or correlation data never replaces it."""
        if type(candidate) is not Operation or candidate.revision != 0:
            raise OperationError("Expected a new registration")
        if candidate != Operation(
            operation_id=candidate.operation_id,
            correlation_id=candidate.correlation_id,
            registered_at=candidate.created_at,
            intent=candidate.intent,
            policy=candidate.policy,
        ):
            raise OperationError("Registration must have pristine history")
        identity = candidate.intent.identity
        with self._db.transaction(write=True) as db:
            current = _find(db, identity.key)
            now = self._clock()
            require_utc(now)
            if current is None:
                if candidate.created_at > now:
                    raise OperationError("Future registration")
                current = candidate
                _write(db, current)
                kind = EventKind.REGISTERED
            elif current.intent.identity == identity:
                kind = EventKind.DUPLICATE
            else:
                kind = EventKind.CONFLICT
            db.execute(
                "INSERT INTO submission_events(operation_id,kind,occurred_at) VALUES (?,?,?)",
                (current.operation_id.hex, kind.value, stamp(now)),
            )
        # Persist a rejected submission without changing the authoritative revision.
        if kind is EventKind.CONFLICT:
            raise OperationConflict("Scoped key is already bound to another intent")
        return Registration(current, kind is EventKind.REGISTERED)

    def get(self, operation_id: UUID) -> Operation | None:
        require_id(operation_id)
        with self._db.transaction(write=False) as db:
            return _read(db, operation_id.hex)

    def find(self, key: OperationKey) -> Operation | None:
        with self._db.transaction(write=False) as db:
            return _find(db, key)

    def apply(self, expected: Operation, change: Change) -> Operation:
        """Compare the entire snapshot under a reserved write lock, then run one domain change."""
        with self._db.transaction(write=True) as db:
            current = _current(db, expected)
            updated = _transition(current, change, self._clock())
            _write(db, updated, current)
        return updated

    def require_dispatch(
        self,
        expected: Operation,
        claim: OperationClaim,
        *,
        key: OperationKey,
        operation_type: str,
        target: str,
        payload: object,
        parameters: dict[str, object],
        check: RetryCheck | None = None,
        arrival_deadline: datetime | None = None,
    ) -> None:
        """Check the durable snapshot. The engine still owns single-send coordination."""
        with self._db.transaction(write=True) as db:
            current = _current(db, expected)
            # BEGIN IMMEDIATE alone can succeed on a read-only WAL connection.
            # Exercise a write without consuming the attempt or altering state.
            db.execute("UPDATE ledger_meta SET suspended=suspended WHERE singleton=1")
            current.require_dispatch(
                claim,
                now=self._clock(),
                key=key,
                operation_type=operation_type,
                target=target,
                payload=payload,
                parameters=parameters,
                check=check,
                arrival_deadline=arrival_deadline,
            )

    def due(self, *, at: datetime, limit: int = 100) -> tuple[UUID, ...]:
        """Discovery only. Due includes expired leases and retries requiring reassessment."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValidationError("Expected a batch size from 1 to 100")
        with self._db.transaction(write=False) as db:
            rows = db.execute(
                """SELECT operation_id FROM operations
                   WHERE due_at <= ? ORDER BY due_at,operation_id LIMIT ?""",
                (stamp(at), limit),
            )
            try:
                return tuple(UUID(row[0]) for row in rows)
            except ValueError:
                raise StorageIntegrityError("Invalid recovery row") from None

    def submissions(self, operation_id: UUID) -> tuple[EventKind, ...]:
        """Read submission decisions independently of immutable lifecycle events."""
        require_id(operation_id)
        with self._db.transaction(write=False) as db:
            rows = db.execute(
                "SELECT kind FROM submission_events WHERE operation_id=? ORDER BY event_id",
                (operation_id.hex,),
            )
            return tuple(EventKind(row[0]) for row in rows)

    def suspend(self) -> None:
        """Persistent write suspension. There is no automatic unlock."""
        self._db.suspend()

    def storage_incident(self) -> str | None:
        """Get the current guard incident ID under the writer lock."""
        return self._db.guard.incident()

    def prepare_guard(self) -> None:
        """Offline provisioning for a verified v1 ledger without a guard. Leaves it blocked."""
        self._db.guard.create(ready=False)

    def resume_after_storage_check(self, incident: str) -> None:
        """Host-only, after quiescence and capacity review. Never lifts manual suspension."""
        with self._db.recover(incident) as db:
            for (oid,) in db.execute("SELECT operation_id FROM operations"):
                _read(db, oid)
