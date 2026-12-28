"""Bounded, host-driven reconciliation. No execution or automatic replay."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from secrets import randbelow
from uuid import UUID, uuid4

from retryledger.domain.claims import (
    ClaimKind,
    OperationClaim,
    require_id,
    require_utc,
)
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import EvidenceSource, Observation, OutcomeEvidence
from retryledger.domain.lifecycle import State
from retryledger.domain.operation import Operation, OperationResult, ProviderReference
from retryledger.domain.retry import retry_after_at
from retryledger.ports.reconciliation import (
    LookupProvider,
    LookupReply,
    LookupRequest,
    LookupScope,
    RecoveryLedger,
)
from retryledger.ports.storage import Action, Finish, StaleSnapshot, Start


class ReconciliationError(OperationError):
    """Invalid configuration, ownership or lookup scope."""


class RecoveryUncommitted(OperationError):
    """Reload authoritative state before further recovery or execution."""

    def __init__(self, operation_id: UUID) -> None:
        self.operation_id = operation_id
        super().__init__("Lookup outcome persistence uncertain. Reload by operation ID.")


def _utc() -> datetime:
    return datetime.now(UTC)


_LEASE = timedelta(seconds=120)
_SECOND = timedelta(seconds=1)


def _delay(count: int, header: str | None, now: datetime) -> str:
    """Positive jittered backoff, capped locally at 60s. Never cap the provider floor."""
    ceiling = min(60, 2**count)
    lower = ceiling // 2
    seconds = lower + randbelow(ceiling - lower + 1)
    if header is not None:
        deadline = retry_after_at(header, received_at=now)
        seconds = max(seconds, -((now - deadline) // _SECOND))
    return str(seconds)


def _decision(
    op: Operation,
    claim: OperationClaim,
    scope: LookupScope,
    reply: object,
    now: datetime,
) -> Finish:
    """Only accept current, operation-wide evidence. Invalid claims fall back to review."""
    review = Finish(claim=claim)
    if type(reply) is not LookupReply:
        return review
    proof = reply.proof
    if (
        type(proof) is not OutcomeEvidence
        or not proof.is_current_for(op.binding(), now=now)
        or proof.observed_at < claim.claimed_at
    ):
        return review
    observation = proof.observation
    source = proof.source
    if observation in (Observation.CONFLICTING, Observation.PARTIAL):
        return Finish(claim=claim, proof=proof)
    if observation is Observation.COMPLETION and source in (
        EvidenceSource.RECEIPT,
        EvidenceSource.MATCHED_EFFECT,
    ):
        ref = reply.reference
        if reply.covers_all_attempts is not True or (
            ref is not None and (type(ref) is not ProviderReference or ref.binding != proof.binding)
        ):
            return review
        return Finish(claim=claim, proof=proof, reference=ref)
    if reply.reference is not None:
        return review
    verified_absence = observation is Observation.NONEXECUTION and source is EvidenceSource.RECEIPT
    protection = (
        observation is Observation.REPLAY_PROTECTION and source is EvidenceSource.IDEMPOTENCY_RECORD
    )
    if verified_absence or protection:
        if reply.covers_all_attempts is not True:
            return review
        if protection and (
            scope.route.protected_replay is not True or not op.policy.allow_protected_replay
        ):
            return review
        # ExecutionEngine still requires fresh checks at scheduling, claim and dispatch.
        return Finish(claim=claim, proof=proof, retry_after=reply.retry_after)
    try:
        delay = _delay(len(op.reconciliations), reply.retry_after, now)
    except ValidationError:
        return review
    return Finish(claim=claim, proof=proof, retry_after=delay)


class RecoveryEngine:
    """One recovery step per operation per call. A later poll handles expired work."""

    def __init__(
        self,
        ledger: RecoveryLedger,
        provider: LookupProvider,
        *,
        scope: LookupScope,
        worker_id: UUID,
        clock: Callable[[], datetime] = _utc,
        lease: timedelta = _LEASE,
    ) -> None:
        require_id(worker_id)
        if type(lease) is not timedelta or lease <= timedelta(0):
            raise ValidationError("Expected a positive lookup lease")
        self._ledger = ledger
        self._provider = provider
        self._scope = scope
        self._worker = worker_id
        self._clock = clock
        self._lease = lease

    def _now(self) -> datetime:
        now = self._clock()
        require_utc(now)
        return now

    def _load(self, operation_id: UUID) -> Operation:
        op = self._ledger.get(operation_id)
        if op is None or not self._scope.matches(op):
            raise ReconciliationError("Missing operation or lookup scope mismatch")
        return op

    def _check_route(self) -> None:
        try:
            actual = self._provider.lookup_scope()
        except Exception:
            raise ReconciliationError("Lookup capability unavailable") from None
        if type(actual) is not LookupScope or actual != self._scope:
            raise ReconciliationError("Lookup capability changed")

    def process_due(self, *, limit: int = 100) -> tuple[OperationResult, ...]:
        """Take a single page of hints. A storage failure stops the batch."""
        ids = self._ledger.recovery_due(self._scope, at=self._now(), limit=limit)
        return tuple(self.recover(oid) for oid in ids)

    def recover(self, operation_id: UUID) -> OperationResult:
        """Expire an abandoned claim or expired retry plan, or perform one due lookup."""
        op = self._load(operation_id)
        now = self._now()
        try:
            if op.claim is not None and now >= op.claim.expires_at:
                return self._ledger.apply(op, Action.EXPIRE).result
            if op.state is State.RETRY_SCHEDULED:
                plan = op._history.schedule
                if plan is not None and now >= plan.expires_at:
                    return self._ledger.apply(op, Action.EXPIRE_RETRY).result
            if op.state is State.UNKNOWN:
                return self._lookup(op, now)
            return op.result
        except StaleSnapshot:
            return self._load(operation_id).result

    def reconcile(self, operation_id: UUID) -> OperationResult:
        """Inspect an uncertain operation without reclaiming a running attempt."""
        op = self._load(operation_id)
        if op.state is not State.UNKNOWN:
            return op.result
        try:
            return self._lookup(op, self._now())
        except StaleSnapshot:
            return self._load(operation_id).result

    def _lookup(self, op: Operation, now: datetime) -> OperationResult:
        if op.next_action_at is not None and now < op.next_action_at:
            return op.result
        self._check_route()
        if not self._scope.supported:
            return self._ledger.apply(op, Action.REQUEST_REVIEW).result
        start = Start(
            kind=ClaimKind.RECONCILIATION,
            claim_id=uuid4(),
            attempt_id=uuid4(),
            worker_id=self._worker,
            expires_at=now + self._lease,
        )
        current = self._ledger.apply(op, start)
        claim = current.claim
        if (
            claim is None
            or claim.claim_id != start.claim_id
            or claim.worker_id != self._worker
            or claim.kind is not ClaimKind.RECONCILIATION
        ):
            raise ReconciliationError("Missing owned lookup claim")
        request = LookupRequest(
            scope=self._scope,
            binding=current.binding(),
            execution_ids=tuple(item.attempt_id for item in current.attempts),
            lookup_id=current.reconciliations[-1].attempt_id,
            lease_expires_at=claim.expires_at,
        )
        self._check_route()
        self._ledger.require_lookup(current)
        if not claim.is_live(now=self._now()):
            raise ReconciliationError("Lookup lease lost")
        try:
            reply = self._provider.reconcile(request)
        except Exception:
            # Record only that we lack evidence. Never store an exception or raw response.
            failed_at = self._now()
            reply = LookupReply(
                proof=OutcomeEvidence(
                    binding=request.binding,
                    source=EvidenceSource.ASSUMPTION,
                    observation=Observation.INCONCLUSIVE,
                    observed_at=failed_at,
                    expires_at=failed_at + _LEASE,
                )
            )
        self._check_route()
        change = _decision(current, claim, self._scope, reply, self._now())
        try:
            return self._ledger.apply(current, change).result
        except StaleSnapshot:
            raise
        except Exception:
            raise RecoveryUncommitted(op.operation_id) from None
