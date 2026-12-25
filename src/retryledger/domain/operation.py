"""Immutable domain transitions. No I/O, persistence or permission to dispatch.

The host validates provider authority and account binding before constructing
evidence. Storage must compare revision and lease atomically and persist all
records before the caller sends a request. Recheck the authoritative
claim and call require_dispatch immediately before each external write.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import datetime
from secrets import randbelow
from uuid import UUID

from retryledger.domain.claims import (
    ClaimKind,
    ClaimSlot,
    OperationClaim,
    require_id,
    require_utc,
)
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import (
    EvidenceBinding,
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey, identify
from retryledger.domain.lifecycle import (
    AttemptOutcome,
    Effect,
    State,
    effect_after_attempt,
    exhausted_retry_target,
    has_edge,
    terminal_evidence_compatible,
)
from retryledger.domain.records import (
    EventKind,
    OperationAttempt,
    OperationEvent,
    ReconciliationAttempt,
    ReconciliationOutcome,
)
from retryledger.domain.retry import RetryCheck, RetryPolicy, RetrySchedule, retry_after_at

_TERMINAL = frozenset({State.SUCCEEDED, State.CONFIRMED, State.FAILED, State.CANCELLED})


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderReference:
    """Opaque business ID only. The adapter must exclude secrets and personal data."""

    binding: EvidenceBinding = field(repr=False)
    value: str = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.binding) is not EvidenceBinding:
            raise ValidationError("Missing provider reference scope")
        if type(self.value) is not str or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", self.value):
            raise ValidationError("Invalid provider reference")


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationResult:
    """Read-only projection. Never use a result as a dispatch authorization."""

    operation_id: UUID
    correlation_id: UUID
    state: State
    effect: Effect
    revision: int
    attempt_count: int
    reconciliation_count: int
    updated_at: datetime
    completed_at: datetime | None
    next_action_at: datetime | None
    reference: ProviderReference | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _History:
    slot: ClaimSlot
    events: tuple[OperationEvent, ...]
    state: State = State.PENDING
    effect: Effect = Effect.VERIFIED_NO_EFFECT
    before_execution: Effect = Effect.VERIFIED_NO_EFFECT
    attempts: tuple[OperationAttempt, ...] = ()
    lookups: tuple[ReconciliationAttempt, ...] = ()
    evidence: tuple[OutcomeEvidence, ...] = ()
    reference: ProviderReference | None = None
    not_before: datetime | None = None
    schedule: RetrySchedule | None = None


def _check_evidence(
    proof: OutcomeEvidence,
    expected: EvidenceBinding,
    started_at: datetime,
    now: datetime,
) -> None:
    if (
        type(proof) is not OutcomeEvidence
        or not proof.is_current_for(expected, now=now)
        or proof.observed_at < started_at
    ):
        raise OperationError("Evidence missing, stale or outside the current scope")


def _execution_outcome(proof: OutcomeEvidence | None) -> AttemptOutcome:
    if proof is None:
        return AttemptOutcome.AMBIGUOUS
    if proof.source is EvidenceSource.RECEIPT:
        if proof.observation is Observation.COMPLETION:
            return AttemptOutcome.VERIFIED_COMPLETION
        if proof.observation is Observation.NONEXECUTION:
            return AttemptOutcome.VERIFIED_NO_EFFECT
    return AttemptOutcome.AMBIGUOUS


def _reconcile(
    proof: OutcomeEvidence | None, attempts: tuple[OperationAttempt, ...]
) -> tuple[ReconciliationOutcome, State, Effect]:
    """A matched effect can establish completion, never absence."""
    if proof is None:
        return ReconciliationOutcome.UNSUPPORTED, State.MANUAL_REVIEW, Effect.UNRESOLVED
    source = proof.source
    observation = proof.observation
    if observation is Observation.PARTIAL:
        return ReconciliationOutcome.PARTIAL, State.MANUAL_REVIEW, Effect.UNRESOLVED
    if observation is Observation.CONFLICTING:
        return ReconciliationOutcome.CONFLICTING, State.MANUAL_REVIEW, Effect.UNRESOLVED
    if observation is Observation.COMPLETION and source in (
        EvidenceSource.RECEIPT,
        EvidenceSource.MATCHED_EFFECT,
    ):
        return ReconciliationOutcome.MATCHED, State.CONFIRMED, Effect.VERIFIED_COMPLETION
    # A replay receipt proves at least one write, even when the total is uncertain.
    # Expiring its authorization window cannot erase that historical observation.
    completed = any(item.outcome is AttemptOutcome.VERIFIED_COMPLETION for item in attempts)
    if source is EvidenceSource.RECEIPT and observation is Observation.NONEXECUTION:
        if completed:
            return ReconciliationOutcome.CONFLICTING, State.MANUAL_REVIEW, Effect.UNRESOLVED
        return ReconciliationOutcome.SAFE_TO_RETRY, State.RETRYABLE, Effect.VERIFIED_NO_EFFECT
    if source is EvidenceSource.IDEMPOTENCY_RECORD and observation is Observation.REPLAY_PROTECTION:
        if completed:
            return ReconciliationOutcome.INCONCLUSIVE, State.MANUAL_REVIEW, Effect.UNRESOLVED
        return ReconciliationOutcome.SAFE_TO_RETRY, State.RETRYABLE, Effect.UNRESOLVED
    return ReconciliationOutcome.INCONCLUSIVE, State.UNKNOWN, Effect.UNRESOLVED


_DEFAULT_POLICY = RetryPolicy()


@dataclass(frozen=True, slots=True, kw_only=True, init=False)
class Operation:
    """Construct a registration. Each guarded change returns a new snapshot.

    History participates in dataclass replacement, but the public constructor
    never accepts history. Generic replacement must fail even when a caller
    supplies a fresh registration time. Internal transitions use _snapshot.
    """

    operation_id: UUID
    correlation_id: UUID
    intent: OperationIntent = field(repr=False)
    policy: RetryPolicy
    _history: _History = field(repr=False)

    def __init__(
        self,
        *,
        operation_id: UUID,
        correlation_id: UUID,
        intent: OperationIntent,
        registered_at: datetime,
        policy: RetryPolicy = _DEFAULT_POLICY,
    ) -> None:
        require_id(operation_id)
        require_id(correlation_id)
        require_utc(registered_at)
        if type(policy) is not RetryPolicy:
            raise ValidationError("Expected a retry policy")
        if type(intent) is not OperationIntent:
            raise ValidationError("Expected an operation intent")
        object.__setattr__(self, "operation_id", operation_id)
        object.__setattr__(self, "correlation_id", correlation_id)
        object.__setattr__(self, "intent", intent)
        object.__setattr__(self, "policy", policy)
        event = OperationEvent(
            operation_id=operation_id,
            revision=0,
            sequence=1,
            kind=EventKind.REGISTERED,
            occurred_at=registered_at,
        )
        initial = _History(slot=ClaimSlot(operation_id=self.operation_id), events=(event,))
        object.__setattr__(self, "_history", initial)

    @property
    def created_at(self) -> datetime:
        return self.events[0].occurred_at

    @property
    def events(self) -> tuple[OperationEvent, ...]:
        return self._history.events

    @property
    def attempts(self) -> tuple[OperationAttempt, ...]:
        return self._history.attempts

    @property
    def reconciliations(self) -> tuple[ReconciliationAttempt, ...]:
        return self._history.lookups

    @property
    def evidence(self) -> tuple[OutcomeEvidence, ...]:
        return self._history.evidence

    @property
    def claim(self) -> OperationClaim | None:
        return self._history.slot.active

    @property
    def revision(self) -> int:
        return self.events[-1].revision

    @property
    def state(self) -> State:
        return self._history.state

    @property
    def effect(self) -> Effect:
        return self._history.effect

    @property
    def next_action_at(self) -> datetime | None:
        plan = self._history.schedule
        if self.state is State.RETRY_SCHEDULED and plan is not None:
            return plan.due_at
        if self.state is State.UNKNOWN:
            return self._history.not_before
        return None

    @property
    def result(self) -> OperationResult:
        updated = self.events[-1].occurred_at
        return OperationResult(
            operation_id=self.operation_id,
            correlation_id=self.correlation_id,
            state=self.state,
            effect=self.effect,
            revision=self.revision,
            attempt_count=len(self.attempts),
            reconciliation_count=len(self.reconciliations),
            updated_at=updated,
            next_action_at=self.next_action_at,
            completed_at=updated if self.state in _TERMINAL else None,
            reference=self._history.reference,
        )

    def binding(self) -> EvidenceBinding:
        """Direct evidence targets the attempt. Lookup evidence covers the operation."""
        if self.state not in (State.EXECUTING, State.RECONCILING):
            raise OperationError("No attempt awaiting evidence")
        return EvidenceBinding(
            operation_id=self.operation_id,
            identity=self.intent.identity,
            revision=self.revision,
            attempt_id=self.attempts[-1].attempt_id if self.state is State.EXECUTING else None,
        )

    def _check_time(self, now: datetime) -> None:
        require_utc(now)
        if now < self.events[-1].occurred_at:
            raise OperationError("Operation time moved backwards")

    def _snapshot(self, history: _History) -> Operation:
        updated = copy(self)
        object.__setattr__(updated, "_history", history)
        return updated

    def _advance(
        self,
        history: _History,
        target: State,
        effect: Effect,
        now: datetime,
        kinds: tuple[EventKind, ...],
        attempt_id: UUID | None = None,
    ) -> Operation:
        self._check_time(now)
        if not has_edge(self.state, target):
            raise OperationError("Invalid lifecycle transition")
        if target in _TERMINAL and not terminal_evidence_compatible(self.state, target, effect):
            raise OperationError("Incompatible terminal outcome")
        events = tuple(
            OperationEvent(
                operation_id=self.operation_id,
                sequence=len(self.events) + offset,
                revision=self.revision + 1,
                kind=kind,
                occurred_at=now,
                attempt_id=attempt_id,
            )
            for offset, kind in enumerate(kinds, start=1)
        )
        return self._snapshot(
            replace(history, state=target, effect=effect, events=self.events + events)
        )

    def retry_binding(self) -> EvidenceBinding:
        """Scope a fresh decision to the latest execution and current revision."""
        if self.state not in (State.RETRYABLE, State.RETRY_SCHEDULED, State.EXECUTING):
            raise OperationError("No retry assessment expected")
        if self.state is State.EXECUTING and self._history.schedule is None:
            raise OperationError("Initial execution has no retry authorization")
        return EvidenceBinding(
            operation_id=self.operation_id,
            identity=self.intent.identity,
            revision=self.revision,
            attempt_id=self.attempts[-1].attempt_id,
        )

    def _retry_deadline(self, check: RetryCheck | None, now: datetime) -> datetime:
        """Recheck the original proof without rebinding it to newer revisions."""
        self._check_time(now)
        if type(check) is not RetryCheck:
            raise OperationError("A fresh provider assessment is required")
        active = self.state is State.EXECUTING
        previous_count = len(self.attempts) - int(active)
        if not 1 <= previous_count < self.policy.max_attempts:
            raise OperationError("Execution budget exhausted")
        effect = self._history.before_execution if active else self.effect
        protected = effect is Effect.UNRESOLVED
        if protected and not self.policy.allow_protected_replay:
            raise OperationError("Protected replay is disabled")
        proof = self.evidence[-1]
        if not proof.observed_at <= now < proof.expires_at:
            raise OperationError("Retry evidence expired")
        deadline = check.deadline(
            expected=self.retry_binding(),
            since=self.events[-1].occurred_at,
            now=now,
            protected=protected,
        )
        deadline = min(deadline, proof.expires_at)
        if self.state is not State.RETRYABLE:
            plan = self._history.schedule
            if plan is None:
                raise OperationError("Missing retry schedule")
            plan.require_due(now=now)
            deadline = min(deadline, plan.expires_at)
        return deadline

    def schedule_retry(
        self,
        *,
        now: datetime,
        check: RetryCheck,
        draw: Callable[[int], int] = randbelow,
    ) -> Operation:
        """Record a single due time. A schedule grants no lasting right to send."""
        if self.state is not State.RETRYABLE:
            raise OperationError("Expected a retryable operation")
        deadline = self._retry_deadline(check, now)
        due = self.policy.due_at(
            attempts=len(self.attempts), now=now, not_before=self._history.not_before, draw=draw
        )
        if due >= deadline:
            return self.request_review(now=now)
        plan = RetrySchedule(due_at=due, expires_at=deadline)
        return self._advance(
            replace(self._history, schedule=plan),
            State.RETRY_SCHEDULED,
            self.effect,
            now,
            (EventKind.RETRY_AUTHORIZED, EventKind.RETRY_SCHEDULED),
            self.attempts[-1].attempt_id,
        )

    def expire_retry(self, *, now: datetime) -> Operation:
        """An expired authorization cannot settle an external outcome."""
        self._check_time(now)
        plan = self._history.schedule
        if self.state is not State.RETRY_SCHEDULED or plan is None or now < plan.expires_at:
            raise OperationError("Expected an expired schedule")
        return self._advance(
            self._history,
            State.MANUAL_REVIEW,
            self.effect,
            now,
            (EventKind.RETRY_EXPIRED, EventKind.REVIEW_REQUIRED),
        )

    def require_dispatch(
        self,
        claim: OperationClaim,
        *,
        now: datetime,
        key: OperationKey,
        operation_type: str,
        target: str,
        payload: object,
        parameters: dict[str, object],
        check: RetryCheck | None = None,
        arrival_deadline: datetime | None = None,
    ) -> None:
        """Validate actual business inputs against a live, already persisted attempt.

        For replay of a possible write the adapter must bound provider arrival
        within retention, including transport time. This pure guard does not
        consume the attempt or send a request. Never reuse a dispatched attempt.
        """
        if self.state is not State.EXECUTING:
            raise OperationError("No execution awaiting dispatch")
        self._history.slot.require_current(claim, now=now)
        actual = identify(
            key,
            operation_type=operation_type,
            target=target,
            payload=payload,
            parameters=parameters,
        )
        if actual != self.intent.identity:
            raise OperationError("Dispatch intent mismatch")
        if len(self.attempts) > 1:
            deadline = self._retry_deadline(check, now)
            if self._history.before_execution is Effect.UNRESOLVED:
                if arrival_deadline is None:
                    raise OperationError("Missing provider arrival bound")
                require_utc(arrival_deadline)
                if not now < arrival_deadline < deadline:
                    raise OperationError("Replay may reach provider outside protection")

    def start(
        self,
        *,
        kind: ClaimKind,
        claim_id: UUID,
        worker_id: UUID,
        attempt_id: UUID,
        now: datetime,
        expires_at: datetime,
        check: RetryCheck | None = None,
    ) -> Operation:
        """Prepare the claim and attempt together, revalidating a scheduled write."""
        plan = self._history.schedule
        if kind is ClaimKind.EXECUTION and self.state is State.PENDING:
            target, event = State.EXECUTING, EventKind.EXECUTION_STARTED
        elif kind is ClaimKind.EXECUTION and self.state is State.RETRY_SCHEDULED:
            deadline = self._retry_deadline(check, now)
            plan = RetrySchedule(due_at=now, expires_at=deadline)
            target, event = State.EXECUTING, EventKind.EXECUTION_STARTED
        elif kind is ClaimKind.RECONCILIATION and self.state is State.UNKNOWN:
            self._check_time(now)
            if self.next_action_at is not None and now < self.next_action_at:
                raise OperationError("Provider delay still active")
            target, event = State.RECONCILING, EventKind.RECONCILIATION_STARTED
        else:
            raise OperationError("Operation is ineligible for this attempt")
        require_id(attempt_id)
        for entry in (*self.attempts, *self.reconciliations):
            if attempt_id == entry.attempt_id or claim_id == entry.claim.claim_id:
                raise OperationError("Reused attempt or claim identifier")
        slot = self._history.slot.acquire(
            claim_id=claim_id, worker_id=worker_id, kind=kind, now=now, expires_at=expires_at
        )
        claim = slot.active
        if claim is None:
            raise OperationError("Missing acquired claim")
        if target is State.EXECUTING:
            execution = OperationAttempt(
                attempt_id=attempt_id, sequence=len(self.attempts) + 1, claim=claim, started_at=now
            )
            history = replace(
                self._history,
                slot=slot,
                attempts=(*self.attempts, execution),
                before_execution=self.effect,
                schedule=plan,
                not_before=None,
            )
        else:
            lookup = ReconciliationAttempt(
                attempt_id=attempt_id,
                sequence=len(self.reconciliations) + 1,
                claim=claim,
                started_at=now,
            )
            history = replace(
                self._history, slot=slot, lookups=(*self.reconciliations, lookup), not_before=None
            )
        return self._advance(
            history, target, Effect.UNRESOLVED, now, (EventKind.CLAIM_ACQUIRED, event), attempt_id
        )

    def renew(self, claim: OperationClaim, *, now: datetime, expires_at: datetime) -> Operation:
        """Lease-only heartbeat. Compare the entire claim in addition to operation revision."""
        self._check_time(now)
        slot = self._history.slot.renew(claim, now=now, expires_at=expires_at)
        return self._snapshot(replace(self._history, slot=slot))

    def finish(
        self,
        claim: OperationClaim,
        *,
        now: datetime,
        proof: OutcomeEvidence | None = None,
        reference: ProviderReference | None = None,
        retry_after: str | None = None,
    ) -> Operation:
        """None means ambiguous execution or unsupported lookup. Use expire for lost leases."""
        slot = self._history.slot
        released = slot.release(claim, now=now)
        if proof is not None:
            _check_evidence(proof, self.binding(), claim.claimed_at, now)
        if reference is not None and (
            type(reference) is not ProviderReference
            or proof is None
            or reference.binding != proof.binding
            or proof.observation is not Observation.COMPLETION
        ):
            raise OperationError("Unbound provider reference")
        history = replace(
            self._history,
            slot=released,
            schedule=None,
            evidence=self.evidence if proof is None else (*self.evidence, proof),
        )
        events: tuple[EventKind, ...]
        if self.state is State.EXECUTING:
            outcome = _execution_outcome(proof)
            execution = self.attempts[-1].finish(slot, claim, now=now, outcome=outcome)
            history = replace(history, attempts=(*self.attempts[:-1], execution))
            attempt_id = execution.attempt_id
            effect = effect_after_attempt(self._history.before_execution, outcome)
            if effect is Effect.VERIFIED_COMPLETION:
                target, events = State.SUCCEEDED, (EventKind.EXECUTION_SUCCEEDED,)
            elif effect is Effect.VERIFIED_NO_EFFECT:
                target, events = State.RETRYABLE, (EventKind.EXECUTION_FAILED,)
            else:
                target, events = State.UNKNOWN, (EventKind.EXECUTION_UNKNOWN,)
        else:
            classification, target, effect = _reconcile(proof, self.attempts)
            lookup = self.reconciliations[-1].finish(slot, claim, now=now, outcome=classification)
            history = replace(history, lookups=(*self.reconciliations[:-1], lookup))
            attempt_id = lookup.attempt_id
            events = (EventKind.RECONCILIATION_COMPLETED,)
            if target is State.MANUAL_REVIEW:
                events += (EventKind.REVIEW_REQUIRED,)
        if reference is not None:
            if effect is not Effect.VERIFIED_COMPLETION:
                raise OperationError("Unverified provider reference")
            history = replace(history, reference=reference)
        needs_review = proof is not None and proof.observation in (
            Observation.PARTIAL,
            Observation.CONFLICTING,
        )
        if retry_after is not None and target in (State.UNKNOWN, State.RETRYABLE):
            try:
                floor = retry_after_at(retry_after, received_at=now)
            except ValidationError:
                needs_review = True
            else:
                history = replace(history, not_before=floor)
        updated = self._advance(history, target, effect, now, events, attempt_id)
        return updated._apply_limits(now=now, needs_review=needs_review)

    def _apply_limits(self, *, now: datetime, needs_review: bool = False) -> Operation:
        spent = len(self.attempts) >= self.policy.max_attempts
        if self.state is State.RETRYABLE and spent:
            target = exhausted_retry_target(self.state, self.effect)
            if target is State.FAILED:
                return self._advance(
                    self._history, target, self.effect, now, (EventKind.RETRY_EXHAUSTED,)
                )
            return self.request_review(now=now)
        if self.state is State.UNKNOWN:
            needs_review |= spent or len(self.reconciliations) >= self.policy.max_reconciliations
        if needs_review and self.state in (State.UNKNOWN, State.RETRYABLE):
            return self.request_review(now=now)
        return self

    def expire(self, claim: OperationClaim, *, now: datetime) -> Operation:
        """Leave the interrupted attempt open in history. Never manufacture a result."""
        slot = self._history.slot.expire(claim, now=now)
        if self.state is State.EXECUTING:
            attempt_id = self.attempts[-1].attempt_id
        else:
            attempt_id = self.reconciliations[-1].attempt_id
        updated = self._advance(
            replace(self._history, slot=slot, schedule=None),
            State.UNKNOWN,
            Effect.UNRESOLVED,
            now,
            (EventKind.CLAIM_EXPIRED,),
            attempt_id,
        )
        return updated._apply_limits(now=now)

    def cancel(self, *, now: datetime) -> Operation:
        if self.state is State.MANUAL_REVIEW:
            raise OperationError("Manual resolution requires a separate audited action")
        return self._advance(
            self._history, State.CANCELLED, self.effect, now, (EventKind.CANCELLED,)
        )

    def request_review(self, *, now: datetime) -> Operation:
        """Finish or recover an active attempt before escalating the operation."""
        if self.claim is not None:
            raise OperationError("Resolve the active claim before requesting review")
        return self._advance(
            self._history, State.MANUAL_REVIEW, self.effect, now, (EventKind.REVIEW_REQUIRED,)
        )
