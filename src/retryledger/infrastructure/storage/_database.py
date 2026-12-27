"""Versioned file ownership and explicit, short SQLite transactions."""

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from retryledger.domain.errors import ValidationError
from retryledger.infrastructure.storage._guard import Guard, WriteFault
from retryledger.ports.storage import StorageIntegrityError, StorageUnavailable

_APP = 0x524C4447
_VERSION = 1
# The manifest covers SQL as stored by SQLite. Add a migration before editing deployed DDL.
_SCHEMA = (
    """CREATE TABLE schema_migrations (
        version INTEGER PRIMARY KEY, checksum TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE ledger_meta (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1), ledger_id TEXT NOT NULL,
        suspended INTEGER NOT NULL CHECK(suspended IN (0,1))
    ) STRICT""",
    """CREATE TABLE operations (
        operation_id TEXT PRIMARY KEY, namespace TEXT NOT NULL, provider TEXT NOT NULL,
        account TEXT NOT NULL, business_key TEXT NOT NULL, correlation_id TEXT NOT NULL,
        policy TEXT NOT NULL, state TEXT NOT NULL, effect TEXT NOT NULL, prior_effect TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision >= 0), fence INTEGER NOT NULL CHECK(fence >= 0),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT,
        not_before TEXT, schedule_at TEXT, expires_at TEXT, due_at TEXT,
        attempts INTEGER NOT NULL CHECK(attempts BETWEEN 0 AND 20),
        lookups INTEGER NOT NULL CHECK(lookups BETWEEN 0 AND 20),
        checksum TEXT NOT NULL CHECK(length(checksum) = 64),
        UNIQUE(namespace,provider,account,business_key),
        CHECK(fence = attempts + lookups),
        CHECK((schedule_at IS NULL) = (expires_at IS NULL)),
        CHECK(expires_at IS NULL OR schedule_at < expires_at)
    ) STRICT""",
    """CREATE INDEX due_operations ON operations(due_at,operation_id)
        WHERE due_at IS NOT NULL""",
    """CREATE TABLE operation_intents (
        operation_id TEXT PRIMARY KEY REFERENCES operations, operation_type TEXT NOT NULL,
        target TEXT NOT NULL, version INTEGER NOT NULL CHECK(version = 1),
        digest TEXT NOT NULL CHECK(length(digest) = 64)
    ) STRICT""",
    """CREATE TABLE operation_claims (
        operation_id TEXT PRIMARY KEY REFERENCES operations, claim_id TEXT NOT NULL,
        worker_id TEXT NOT NULL, kind TEXT NOT NULL, fence INTEGER NOT NULL CHECK(fence > 0),
        claimed_at TEXT NOT NULL, heartbeat_at TEXT NOT NULL, expires_at TEXT NOT NULL,
        CHECK(claimed_at <= heartbeat_at AND heartbeat_at < expires_at)
    ) STRICT""",
    *(
        f"""CREATE TABLE {name} (
        operation_id TEXT NOT NULL REFERENCES operations,
        sequence INTEGER NOT NULL CHECK(sequence BETWEEN 1 AND 20),
        attempt_id TEXT NOT NULL, claim_id TEXT NOT NULL, details TEXT NOT NULL,
        PRIMARY KEY(operation_id,sequence), UNIQUE(operation_id,attempt_id),
        UNIQUE(operation_id,claim_id)
    ) STRICT"""
        for name in ("operation_attempts", "reconciliation_attempts")
    ),
    """CREATE TABLE operation_events (
        operation_id TEXT NOT NULL REFERENCES operations,
        sequence INTEGER NOT NULL CHECK(sequence>0),
        revision INTEGER NOT NULL CHECK(revision>=0), kind TEXT NOT NULL, occurred_at TEXT NOT NULL,
        attempt_id TEXT, PRIMARY KEY(operation_id,sequence)
    ) STRICT""",
    """CREATE TABLE provider_references (
        operation_id TEXT PRIMARY KEY REFERENCES operations, reference TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE submission_events (
        event_id INTEGER PRIMARY KEY, operation_id TEXT NOT NULL REFERENCES operations,
        kind TEXT NOT NULL CHECK(kind IN ('registered','duplicate','conflict')),
        occurred_at TEXT NOT NULL
    ) STRICT""",
    "CREATE INDEX submissions_by_id ON submission_events(operation_id,event_id)",
)
_CHECKSUM = hashlib.sha256("\n".join(_SCHEMA).encode()).hexdigest()


def _migrate(db: sqlite3.Connection) -> None:
    for statement in _SCHEMA:
        db.execute(statement)
    db.execute("INSERT INTO schema_migrations VALUES (?,?)", (_VERSION, _CHECKSUM))
    db.execute("INSERT INTO ledger_meta VALUES (1,?,0)", (uuid4().hex,))
    db.execute(f"PRAGMA application_id={_APP}")
    db.execute(f"PRAGMA user_version={_VERSION}")


def _verify(db: sqlite3.Connection) -> tuple[str, bool]:
    objects = db.execute(
        "SELECT sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*' ORDER BY name"
    )
    if (
        db.execute("PRAGMA application_id").fetchone() != (_APP,)
        or db.execute("PRAGMA user_version").fetchone() != (_VERSION,)
        or {row[0] for row in objects} != set(_SCHEMA)
        or db.execute("SELECT * FROM schema_migrations").fetchall() != [(_VERSION, _CHECKSUM)]
    ):
        raise StorageIntegrityError("Unrecognized ledger or migration")
    meta = db.execute("SELECT ledger_id,suspended FROM ledger_meta WHERE singleton=1").fetchone()
    if meta is None or meta[1] not in (0, 1):
        raise StorageIntegrityError("Missing or invalid ledger metadata")
    try:
        identity = UUID(hex=meta[0])
    except ValueError:
        raise StorageIntegrityError("Invalid ledger identifier") from None
    if not identity.int or identity.hex != meta[0]:
        raise StorageIntegrityError("Invalid ledger identifier")
    return identity.hex, bool(meta[1])


def _require_wal_fix() -> None:
    """Reject unqualified SQLite releases before touching a ledger file."""
    version = sqlite3.sqlite_version_info
    if version < (3, 51, 3) and version not in ((3, 44, 6), (3, 50, 7)):
        raise StorageUnavailable(
            "SQLite WAL-reset fix required. Use SQLite 3.51.3+ or backport 3.44.6 or 3.50.7."
        )


class Database:
    """The host supplies a trusted local directory. Opening never creates a missing file."""

    guard: Guard

    def __init__(self, path: Path, timeout_ms: int, *, create: bool) -> None:
        if type(timeout_ms) is not int or not 0 <= timeout_ms <= 30_000:
            raise ValidationError("Expected a timeout from 0 to 30000 milliseconds")
        if (
            not isinstance(path, Path)
            or path.name == ":memory:"
            or not path.name
            or path.as_posix().startswith("//")
        ):
            raise ValidationError("Expected a local file path")
        _require_wal_fix()
        self._timeout = timeout_ms
        self._identity: str | None = None
        try:
            self._path = path.absolute()
            if self._path.is_symlink():
                raise StorageIntegrityError("Ledger path must not be a symbolic link")
            if create:
                if self._path.exists():
                    raise StorageUnavailable("Ledger already exists")
                for suffix in ("-wal", "-shm", "-journal", ".rlguard"):
                    if Path(str(self._path) + suffix).exists():
                        raise StorageIntegrityError("Existing SQLite sidecar")
                self._path.touch(mode=0o600, exist_ok=False)
            self._uri = self._path.as_uri() + "?mode=rw"
        except (OSError, ValueError):
            raise StorageUnavailable("Cannot initialize ledger path") from None
        with self._sql(write=create, initialize=create) as db:
            if db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
                raise StorageIntegrityError("SQLite integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageIntegrityError("Broken foreign key")

        self.guard = Guard(self._path, self._verified_identity(), timeout_ms)
        if create:
            self.guard.create(ready=True)

    def _verified_identity(self) -> str:
        """The opening transaction sets the identity after schema verification."""
        if self._identity is None:
            raise StorageIntegrityError("Missing ledger identity")
        return self._identity

    @contextmanager
    def transaction(self, *, write: bool, suspend: bool = False) -> Iterator[sqlite3.Connection]:
        if not write:
            with self._sql(write=False) as db:
                yield db
            return
        if suspend and not self.guard.path.exists():
            # A quarantined backup may have no companion. Never grant permission here.
            self.guard.create(ready=False)
        with self.guard.writer(suspend=suspend), self._sql(write=True, suspend=suspend) as db:
            yield db

    @contextmanager
    def recover(self, incident: str) -> Iterator[sqlite3.Connection]:
        with self.guard.recovery(incident), self._sql(write=True) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise StorageIntegrityError("SQLite integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageIntegrityError("Broken foreign key")
            yield db
            # Exercise a dirty page and FULL commit before clearing the external guard.
            # _sql verified the manual flag was zero under BEGIN IMMEDIATE.
            db.execute("UPDATE ledger_meta SET suspended=1 WHERE singleton=1")
            db.execute("UPDATE ledger_meta SET suspended=0 WHERE singleton=1")

    @contextmanager
    def _sql(
        self, *, write: bool, initialize: bool = False, suspend: bool = False
    ) -> Iterator[sqlite3.Connection]:
        try:
            connection = sqlite3.connect(
                self._uri, uri=True, timeout=self._timeout / 1000, autocommit=True
            )
            with closing(connection) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA synchronous=FULL")
                journal = "PRAGMA journal_mode=WAL" if initialize else "PRAGMA journal_mode"
                if (
                    db.execute(journal).fetchone() != ("wal",)
                    or db.execute("PRAGMA foreign_keys").fetchone() != (1,)
                    or db.execute("PRAGMA synchronous").fetchone() != (2,)
                ):
                    raise StorageIntegrityError("Required SQLite settings unavailable")
                if not write:
                    db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                try:
                    if initialize:
                        _migrate(db)
                    identity, locked = _verify(db)
                    if self._identity is None:
                        self._identity = identity
                    if identity != self._identity:
                        raise StorageIntegrityError("Ledger identity changed")
                    if write and locked and not suspend:
                        raise StorageUnavailable("Ledger writes suspended")
                    yield db
                    db.execute("COMMIT")
                except BaseException:
                    if db.in_transaction:
                        db.execute("ROLLBACK")
                    raise
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", 0) & 255
            # A rollback or close failure must not mask the original storage fault.
            cause: BaseException | None = error
            while isinstance(cause, sqlite3.Error):
                if getattr(cause, "sqlite_errorcode", 0) & 255 in (
                    sqlite3.SQLITE_FULL,
                    sqlite3.SQLITE_IOERR,
                ):
                    raise WriteFault("SQLite storage fault") from None
                cause = cause.__context__
            if code in {
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
                sqlite3.SQLITE_CANTOPEN,
                sqlite3.SQLITE_READONLY,
            }:
                raise StorageUnavailable("SQLite operation unavailable") from None
            raise StorageIntegrityError("SQLite validation or transaction failed") from None

    def suspend(self) -> None:
        with self.transaction(write=True, suspend=True) as db:
            db.execute("UPDATE ledger_meta SET suspended=1 WHERE singleton=1")
