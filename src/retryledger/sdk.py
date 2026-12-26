"""Synchronous, route-scoped RetryLedger API. The caller owns the provider."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Protocol, Self
from uuid import UUID, uuid4

from retryledger.application.execution import ExecutionEngine
from retryledger.application.recovery import RecoveryEngine
from retryledger.config.settings import Settings
from retryledger.domain.claims import require_counter, require_id, require_utc
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import OperationIntent
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import Effect
from retryledger.domain.operation import Operation, OperationResult
from retryledger.domain.records import OperationEvent
from retryledger.domain.retry import RetryPolicy
from retryledger.infrastructure.storage.recovery import SQLiteRecoveryLedger
from retryledger.ports.provider import ExecutionProvider, Inputs, Resolver
from retryledger.ports.reconciliation import LookupProvider, LookupScope
from retryledger.ports.storage import Action, StaleSnapshot


class Provider(ExecutionProvider, LookupProvider, Protocol):
    """A trusted account-bound execution and lookup adapter."""

    def intent(self, key: OperationKey, payload: object) -> OperationIntent: ...


class CancelReason(Enum):
    WITHDRAWN = "withdrawn"
    SUPERSEDED = "superseded"


@dataclass(frozen=True, slots=True)
class Cancellation:
    """Host authorization request. Only a ledger event proves cancellation committed."""

    operation_id: UUID
    revision: int
    actor_id: UUID
    reason: CancelReason
    requested_at: datetime


def _utc() -> datetime:
    return datetime.now(UTC)


_DEFAULT = RetryPolicy()


class Client:
    """One local ledger and one route. No background workers or implicit replay."""

    def __init__(
        self,
        settings: Settings,
        provider: Provider,
        *,
        create: bool = False,
        clock: Callable[[], datetime] = _utc,
        authorize_and_record: Callable[[Cancellation], bool] | None = None,
    ) -> None:
        config = Settings.model_validate(settings)
        self._provider = provider
        try:
            self._scope = provider.lookup_scope()
        except Exception:
            raise OperationError("Provider scope unavailable") from None
        self._closed = False
        self._check()
        self._clock = clock
        require_utc(clock())
        self._authorize = authorize_and_record
        self._batch = config.batch_size
        self._ledger = SQLiteRecoveryLedger(
            config.path, create=create, timeout_ms=config.timeout_ms, clock=clock
        )
        worker = uuid4()
        lease = timedelta(seconds=config.lease_seconds)
        self._execution = ExecutionEngine(
            self._ledger, provider, worker_id=worker, clock=clock, lease=lease
        )
        self._recovery = RecoveryEngine(
            self._ledger, provider, scope=self._scope, worker_id=worker, clock=clock, lease=lease
        )

    def _check(self) -> LookupScope:
        if self._closed:
            raise OperationError("Client closed")
        try:
            scope = self._provider.lookup_scope()
            route = self._provider.capabilities()
        except Exception:
            raise OperationError("Provider unavailable") from None
        if type(scope) is not LookupScope or scope != self._scope or scope.route != route:
            raise OperationError("Provider route changed")
        return scope

    def _load(self, operation_id: UUID) -> Operation:
        scope = self._check()
        op = self._ledger.get(operation_id)
        if op is None or not scope.matches(op):
            raise OperationError("Operation unavailable in this scope")
        return op

    def __enter__(self) -> Self:
        self._check()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        """Disable further use. The ledger closes its connection after each transaction."""
        self._closed = True

    def _key(self, key: str) -> OperationKey:
        scope = self._check()
        return OperationKey(scope.namespace, scope.route.provider, scope.route.account, key)

    def execute(
        self, key: str, payload: object, *, policy: RetryPolicy = _DEFAULT
    ) -> OperationResult:
        """Register business data and make at most one initial attempt."""
        identity = self._key(key)
        intent = self._provider.intent(identity, payload)
        route = self._check().route
        if (
            intent.identity.key != identity
            or intent.target != route.target
            or intent.operation_type != route.operation_type
        ):
            raise OperationError("Provider intent mismatch")
        return self._execution.execute(intent, Inputs(payload), policy=policy)

    def find(self, key: str) -> OperationResult | None:
        """Find an existing submission after restart without resubmitting it."""
        op = self._ledger.find(self._key(key))
        return op.result if op is not None and self._scope.matches(op) else None

    def get(self, operation_id: UUID) -> OperationResult:
        return self._load(operation_id).result

    def history(self, operation_id: UUID) -> tuple[OperationEvent, ...]:
        """Return ordered lifecycle events without payloads or provider responses."""
        return self._load(operation_id).events

    def reconcile(self, operation_id: UUID) -> OperationResult:
        self._check()
        return self._recovery.reconcile(operation_id)

    def recover(self, operation_id: UUID) -> OperationResult:
        self._check()
        return self._recovery.recover(operation_id)

    def process_due(self) -> tuple[OperationResult, ...]:
        """One bounded page of recovery work. Never dispatch scheduled writes."""
        self._check()
        return self._recovery.process_due(limit=self._batch)

    def schedule_retry(self, operation_id: UUID) -> OperationResult:
        self._load(operation_id)
        return self._execution.schedule_retry(operation_id)

    def dispatch_scheduled(self, operation_id: UUID, inputs: Inputs | Resolver) -> OperationResult:
        """Revalidate the supplied business inputs and evidence at dispatch."""
        self._load(operation_id)
        return self._execution.dispatch_scheduled(operation_id, inputs)

    def cancel(
        self, operation_id: UUID, *, revision: int, actor_id: UUID, reason: CancelReason
    ) -> OperationResult:
        """Require a durable host authorization record and compare the original snapshot."""
        require_id(actor_id)
        require_counter(revision, minimum=0)
        if type(reason) is not CancelReason:
            raise ValidationError("Expected a cancellation reason")
        op = self._load(operation_id)
        if op.revision != revision:
            raise StaleSnapshot("Reload the operation before cancellation")
        if self._authorize is None or op.effect is not Effect.VERIFIED_NO_EFFECT:
            raise OperationError("Cancellation unavailable")
        now = self._clock()
        require_utc(now)
        op.cancel(now=now)
        request = Cancellation(operation_id, revision, actor_id, reason, now)
        try:
            approved = self._authorize(request)
        except Exception:
            raise OperationError("Authorization unavailable") from None
        if approved is not True:
            raise OperationError("Cancellation denied")
        self._check()
        return self._ledger.apply(op, Action.CANCEL).result
