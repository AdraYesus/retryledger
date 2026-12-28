"""Recovery queries over the existing SQLite v1 schema. No migrations."""

from datetime import datetime
from uuid import UUID

from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.lifecycle import State
from retryledger.domain.operation import Operation
from retryledger.infrastructure.storage._snapshot import stamp
from retryledger.infrastructure.storage.sqlite import SQLiteLedger, _current
from retryledger.ports.reconciliation import LookupScope
from retryledger.ports.storage import StorageIntegrityError


class SQLiteRecoveryLedger(SQLiteLedger):
    """Keep recovery independent of the size of the pending execution queue."""

    def recovery_due(
        self, scope: LookupScope, *, at: datetime, limit: int = 100
    ) -> tuple[UUID, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValidationError("Expected a recovery limit from 1 to 100")
        route = scope.route
        cutoff = stamp(at)
        with self._db.transaction(write=False) as db:
            rows = db.execute(
                """SELECT o.operation_id
                   FROM operations AS o JOIN operation_intents AS i USING (operation_id)
                   WHERE o.due_at <= ? AND o.namespace = ? AND o.provider = ?
                     AND o.account = ? AND i.operation_type = ? AND i.target = ?
                     AND (o.state IN ('EXECUTING', 'RECONCILING', 'UNKNOWN')
                          OR (o.state = 'RETRY_SCHEDULED' AND o.expires_at <= ?))
                   ORDER BY o.due_at, o.operation_id LIMIT ?""",
                (
                    cutoff,
                    scope.namespace,
                    route.provider,
                    route.account,
                    route.operation_type,
                    route.target,
                    cutoff,
                    limit,
                ),
            )
            try:
                return tuple(UUID(row[0]) for row in rows)
            except ValueError:
                raise StorageIntegrityError("Invalid recovery identifier") from None

    def require_lookup(self, expected: Operation) -> None:
        """Recheck ownership and write availability before leaving for the lookup."""
        with self._db.transaction(write=True) as db:
            op = _current(db, expected)
            if op.state is not State.RECONCILING or op.claim is None:
                raise OperationError("No active lookup")
            db.execute("UPDATE ledger_meta SET suspended=suspended WHERE singleton=1")
            if not op.claim.is_live(now=self._clock()):
                raise OperationError("Expired lookup")
