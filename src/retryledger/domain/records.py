"""Immutable attempt and audit records. Classifications never authorize replay."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from uuid import UUID

from retryledger.domain.claims import (
    ClaimKind,
    ClaimSlot,
    OperationClaim,
    require_counter,
    require_id,
    require_utc,
)
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.lifecycle import AttemptOutcome


class ReconciliationOutcome(Enum):
    MATCHED = "matched"
    SAFE_TO_RETRY = "safe_to_retry"
    INCONCLUSIVE = "inconclusive"
    CONFLICTING = "conflicting"
    UNSUPPORTED = "unsupported"
    TERMINAL_FAILURE = "terminal_failure"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True, kw_only=True)
class _Attempt:
    """Keep the original lease snapshot for attribution across heartbeats."""

    attempt_id: UUID
    sequence: int
    claim: OperationClaim
    started_at: datetime
    finished_at: datetime | None = None
    finished_under: OperationClaim | None = None

    def _validate(self, kind: ClaimKind, *, complete: bool) -> None:
        require_id(self.attempt_id)
        require_counter(self.sequence)
        if type(self.claim) is not OperationClaim or self.claim.kind is not kind:
            raise ValidationError("Incorrect claim for attempt")
        if not self.claim.is_live(now=self.started_at):
            raise ValidationError("Attempt started outside the lease")
        if not complete:
            if self.finished_at is not None or self.finished_under is not None:
                raise ValidationError("Unfinished attempt has completion fields")
            return
        if self.finished_at is None or type(self.finished_under) is not OperationClaim:
            raise ValidationError("Missing completion time or lease")
        if not self.finished_under.is_live(now=self.finished_at):
            raise ValidationError("Completion outside the lease")
        if not self._matches(self.finished_under, self.finished_at):
            raise ValidationError("Completion does not match the original attempt")

    def _matches(self, current: OperationClaim, now: datetime) -> bool:
        original = self.claim
        return (
            current.operation_id == original.operation_id
            and current.claim_id == original.claim_id
            and current.worker_id == original.worker_id
            and current.kind is original.kind
            and current.fence == original.fence
            and current.claimed_at == original.claimed_at
            and current.heartbeat_at >= original.heartbeat_at
            and current.expires_at >= original.expires_at
            and now >= self.started_at
        )

    def _guard_finish(self, slot: ClaimSlot, current: OperationClaim, now: datetime) -> None:
        if self.finished_at is not None:
            raise OperationError("Attempt already finished")
        slot.require_current(current, now=now)
        if not self._matches(current, now):
            raise OperationError("Current lease cannot finish this attempt")


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationAttempt(_Attempt):
    """A single execution result cannot settle earlier uncertain effects."""

    outcome: AttemptOutcome | None = None

    def __post_init__(self) -> None:
        self._validate(ClaimKind.EXECUTION, complete=self.outcome is not None)
        if self.outcome is not None and type(self.outcome) is not AttemptOutcome:
            raise ValidationError("Invalid execution outcome")

    def finish(
        self, slot: ClaimSlot, current: OperationClaim, *, now: datetime, outcome: AttemptOutcome
    ) -> OperationAttempt:
        self._guard_finish(slot, current, now)
        return replace(self, finished_at=now, finished_under=current, outcome=outcome)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReconciliationAttempt(_Attempt):
    """A lookup has its own sequence and classification, separate from execution."""

    outcome: ReconciliationOutcome | None = None

    def __post_init__(self) -> None:
        self._validate(ClaimKind.RECONCILIATION, complete=self.outcome is not None)
        if self.outcome is not None and type(self.outcome) is not ReconciliationOutcome:
            raise ValidationError("Invalid reconciliation outcome")

    def finish(
        self,
        slot: ClaimSlot,
        current: OperationClaim,
        *,
        now: datetime,
        outcome: ReconciliationOutcome,
    ) -> ReconciliationAttempt:
        self._guard_finish(slot, current, now)
        return replace(self, finished_at=now, finished_under=current, outcome=outcome)


class EventKind(Enum):
    REGISTERED = "registered"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"
    CLAIM_ACQUIRED = "claim_acquired"
    CLAIM_EXPIRED = "claim_expired"
    EXECUTION_STARTED = "execution_started"
    EXECUTION_SUCCEEDED = "execution_succeeded"
    EXECUTION_UNKNOWN = "execution_unknown"
    EXECUTION_FAILED = "execution_failed"
    RECONCILIATION_STARTED = "reconciliation_started"
    RECONCILIATION_COMPLETED = "reconciliation_completed"
    RETRY_EXHAUSTED = "retry_exhausted"
    RETRY_EXPIRED = "retry_expired"
    RETRY_AUTHORIZED = "retry_authorized"
    RETRY_SCHEDULED = "retry_scheduled"
    REVIEW_REQUIRED = "review_required"
    RECOVERY_STARTED = "recovery_started"
    CANCELLED = "cancelled"


_ATTEMPT_EVENTS = frozenset(
    {
        EventKind.EXECUTION_STARTED,
        EventKind.EXECUTION_SUCCEEDED,
        EventKind.EXECUTION_UNKNOWN,
        EventKind.EXECUTION_FAILED,
        EventKind.RECONCILIATION_STARTED,
        EventKind.RECONCILIATION_COMPLETED,
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationEvent:
    """Allowlisted audit fields only. Sequence uniqueness belongs to storage."""

    operation_id: UUID
    sequence: int
    revision: int
    kind: EventKind
    occurred_at: datetime
    attempt_id: UUID | None = None

    def __post_init__(self) -> None:
        require_id(self.operation_id)
        require_counter(self.sequence)
        require_counter(self.revision, minimum=0)
        require_utc(self.occurred_at)
        if type(self.kind) is not EventKind:
            raise ValidationError("Invalid event kind")
        if self.attempt_id is not None:
            require_id(self.attempt_id)
        if self.kind in _ATTEMPT_EVENTS and self.attempt_id is None:
            raise ValidationError("Attempt event requires an attempt identifier")
