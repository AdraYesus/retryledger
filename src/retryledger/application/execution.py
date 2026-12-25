"""One durable attempt per invocation. No sleeps, polling or hidden retries."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from retryledger.domain.claims import ClaimKind, OperationClaim, require_id, require_utc
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import (
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import identify
from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.operation import Operation, OperationResult, ProviderReference
from retryledger.domain.retry import RetryPolicy
from retryledger.ports.provider import (
    Assessment,
    Capabilities,
    Dispatch,
    ExecutionProvider,
    Inputs,
    Reply,
    Resolver,
)
from retryledger.ports.storage import Finish, Ledger, Schedule, StaleSnapshot, Start


class OutcomeUncommitted(OperationError):
    """The provider may have executed. Reload by ID and reconcile before any further write."""

    def __init__(self, operation_id: UUID) -> None:
        self.operation_id = operation_id
        super().__init__("Outcome persistence uncertain. Reload and reconcile.")


def _utc() -> datetime:
    return datetime.now(UTC)


def _resolve(intent: OperationIntent, source: Inputs | Resolver) -> tuple[bytes, bytes]:
    try:
        data = source(intent) if callable(source) else source
    except Exception:
        raise OperationError("Business input resolution failed") from None
    if type(data) is not Inputs:
        raise OperationError("Missing business inputs")
    identity = identify(
        intent.identity.key,
        operation_type=intent.operation_type,
        target=intent.target,
        payload=data.payload,
        parameters=data.parameters,
    )
    if identity != intent.identity:
        raise OperationError("Resolved business inputs differ from registered intent")

    def freeze(value: object) -> bytes:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")

    return freeze(data.payload), freeze(data.parameters)


def _classify(
    op: Operation, claim: OperationClaim, prior: Effect, reply: object, now: datetime
) -> Finish:
    """A status alone never proves completion, nonexecution or replay safety."""
    if type(reply) is not Reply:
        return Finish(claim=claim)
    uncertain = Finish(claim=claim, retry_after=reply.retry_after)
    proof = reply.proof
    if (
        type(proof) is not OutcomeEvidence
        or not proof.is_current_for(op.binding(), now=now)
        or proof.observed_at < claim.claimed_at
    ):
        return uncertain
    if proof.observation in (Observation.PARTIAL, Observation.CONFLICTING):
        return Finish(claim=claim, proof=proof, retry_after=reply.retry_after)
    if proof.source is not EvidenceSource.RECEIPT:
        return uncertain
    status = reply.status
    ref = reply.reference
    if status is not None and type(status) is not int:
        return uncertain
    if proof.observation is Observation.COMPLETION:
        if status is None or status in (202, 206, 207) or not 200 <= status < 300:
            return uncertain
        if ref is not None and (type(ref) is not ProviderReference or ref.binding != proof.binding):
            return uncertain
        # A receipt for this send cannot resolve an earlier unknown effect.
        if prior is Effect.UNRESOLVED:
            ref = None
    elif (
        proof.observation is not Observation.NONEXECUTION
        or ref is not None
        or (status is not None and not 400 <= status < 500)
    ):
        return uncertain
    return Finish(claim=claim, proof=proof, reference=ref, retry_after=reply.retry_after)


_DEFAULT_LEASE = timedelta(seconds=120)
_DEFAULT_POLICY = RetryPolicy()


class ExecutionEngine:
    """Coordinate synchronous writes against a shared durable ledger.

    Use the same trusted UTC time source as the ledger. A failed preflight after
    acquisition leaves a durable attempt for lease recovery. Never send it again.
    """

    def __init__(
        self,
        ledger: Ledger,
        provider: ExecutionProvider,
        *,
        worker_id: UUID,
        clock: Callable[[], datetime] = _utc,
        lease: timedelta = _DEFAULT_LEASE,
    ) -> None:
        require_id(worker_id)
        if type(lease) is not timedelta or lease <= timedelta(0):
            raise ValidationError("Expected a positive lease")
        self._ledger = ledger
        self._provider = provider
        self._worker = worker_id
        self._clock = clock
        self._lease = lease

    def _load(self, operation_id: UUID) -> Operation:
        op = self._ledger.get(operation_id)
        if op is None:
            raise OperationError("Missing registered operation")
        return op

    def _route(self, op: Operation, protected: bool) -> Capabilities:
        key = op.intent.identity.key
        try:
            route = self._provider.capabilities()
        except Exception:
            raise OperationError("Provider capabilities unavailable") from None
        if (
            type(route) is not Capabilities
            or route.provider != key.provider
            or route.account != key.provider_account
            or route.operation_type != op.intent.operation_type
            or route.target != op.intent.target
            or (protected and route.protected_replay is not True)
        ):
            raise OperationError("Provider route or replay capability mismatch")
        return route

    def _assess(self, op: Operation) -> Assessment:
        try:
            assessment = self._provider.assess(op)
        except Exception:
            raise OperationError("Provider retry assessment failed") from None
        if type(assessment) is not Assessment:
            raise OperationError("Invalid retry assessment")
        return assessment

    def execute(
        self,
        intent: OperationIntent,
        inputs: Inputs | Resolver,
        *,
        policy: RetryPolicy = _DEFAULT_POLICY,
    ) -> OperationResult:
        """Register or reuse a scoped intent. Only PENDING can start here."""
        op = self._ledger.register(
            Operation(
                operation_id=uuid4(),
                correlation_id=uuid4(),
                intent=intent,
                registered_at=self._clock(),
                policy=policy,
            )
        ).operation
        if op.state is not State.PENDING:
            return op.result
        return self._send(op, inputs)

    def schedule_retry(self, operation_id: UUID) -> OperationResult:
        """Persist one jittered plan. No execution or implicit retry loop."""
        op = self._load(operation_id)
        if op.state is not State.RETRYABLE:
            raise OperationError("Expected a retryable operation")
        self._route(op, op.effect is Effect.UNRESOLVED)
        return self._ledger.apply(op, Schedule(self._assess(op).check)).result

    def dispatch_scheduled(self, operation_id: UUID, inputs: Inputs | Resolver) -> OperationResult:
        """Start a new attempt only inside an authorized schedule."""
        op = self._load(operation_id)
        if op.state is not State.RETRY_SCHEDULED:
            raise OperationError("Expected a scheduled retry")
        return self._send(op, inputs)

    def _send(self, op: Operation, inputs: Inputs | Resolver) -> OperationResult:
        retry = op.state is State.RETRY_SCHEDULED
        protected = op.effect is Effect.UNRESOLVED
        body, params = _resolve(op.intent, inputs)
        self._route(op, protected)
        check = self._assess(op).check if retry else None
        start = Start(
            kind=ClaimKind.EXECUTION,
            claim_id=uuid4(),
            attempt_id=uuid4(),
            worker_id=self._worker,
            expires_at=self._clock() + self._lease,
            check=check,
        )
        try:
            current = self._ledger.apply(op, start)
        except StaleSnapshot:
            # The losing worker may observe the winner but never takes over its attempt.
            return self._load(op.operation_id).result
        claim = current.claim
        if claim is None or claim.claim_id != start.claim_id or claim.worker_id != self._worker:
            raise OperationError("Missing owned execution claim")
        latest = self._assess(current) if retry else None
        request = Dispatch(
            binding=current.binding(),
            route=self._route(current, protected),
            payload_json=body,
            parameters_json=params,
            lease_expires_at=claim.expires_at,
            arrival_deadline=latest.arrival_deadline if latest else None,
        )
        payload = json.loads(body)
        parameters = json.loads(params)
        self._ledger.require_dispatch(
            current,
            claim,
            key=current.intent.identity.key,
            operation_type=current.intent.operation_type,
            target=current.intent.target,
            payload=payload,
            parameters=parameters,
            check=latest.check if latest else None,
            arrival_deadline=request.arrival_deadline,
        )
        # The transaction may have taken time to commit. Recheck the local
        # lease and evidence window after the connection is released.
        current.require_dispatch(
            claim,
            now=self._clock(),
            key=current.intent.identity.key,
            operation_type=current.intent.operation_type,
            target=current.intent.target,
            payload=payload,
            parameters=parameters,
            check=latest.check if latest else None,
            arrival_deadline=request.arrival_deadline,
        )
        try:
            reply: object = self._provider.execute(request)
        except Exception:
            # Timeout, malformed transport, adapter failure or lost response.
            reply = None
        try:
            now = self._clock()
            require_utc(now)
            change = _classify(current, claim, op.effect, reply, now)
            return self._ledger.apply(current, change).result
        except Exception:
            raise OutcomeUncommitted(op.operation_id) from None
