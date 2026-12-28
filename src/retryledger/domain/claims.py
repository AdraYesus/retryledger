"""Local worker ownership. Storage must compare the current row atomically.

Lease expiry never proves that an external request was stopped. Recover the
operation and record uncertainty in the same transaction that clears its claim.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import Enum
from uuid import UUID

from retryledger.domain.errors import OperationError, ValidationError


class ClaimKind(Enum):
    EXECUTION = "execution"
    RECONCILIATION = "reconciliation"


def require_id(value: UUID) -> None:
    if type(value) is not UUID or value.int == 0:
        raise ValidationError("Expected a nonzero UUID")


def require_utc(value: datetime) -> None:
    if type(value) is not datetime or value.tzinfo is not UTC:
        raise ValidationError("Expected UTC timestamp")


def require_counter(value: int, *, minimum: int = 1) -> None:
    if type(value) is not int or value < minimum:
        raise ValidationError("Invalid counter")


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationClaim:
    """One immutable lease snapshot. Renewals preserve ownership and fence."""

    operation_id: UUID
    claim_id: UUID
    worker_id: UUID
    kind: ClaimKind
    fence: int
    claimed_at: datetime
    heartbeat_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        for identifier in (self.operation_id, self.claim_id, self.worker_id):
            require_id(identifier)
        if type(self.kind) is not ClaimKind:
            raise ValidationError("Invalid claim kind")
        require_counter(self.fence)
        for value in (self.claimed_at, self.heartbeat_at, self.expires_at):
            require_utc(value)
        if not self.claimed_at <= self.heartbeat_at < self.expires_at:
            raise ValidationError("Invalid claim interval")

    def is_live(self, *, now: datetime) -> bool:
        require_utc(now)
        return self.heartbeat_at <= now < self.expires_at


@dataclass(frozen=True, slots=True, kw_only=True)
class ClaimSlot:
    """Per-operation fencing history. Even a vacant slot retains its last fence."""

    operation_id: UUID
    last_fence: int = 0
    active: OperationClaim | None = None

    def __post_init__(self) -> None:
        require_id(self.operation_id)
        require_counter(self.last_fence, minimum=0)
        if self.active is not None and (
            type(self.active) is not OperationClaim
            or self.active.operation_id != self.operation_id
            or self.active.fence != self.last_fence
        ):
            raise ValidationError("Claim does not match operation or fence")

    def acquire(
        self,
        *,
        claim_id: UUID,
        worker_id: UUID,
        kind: ClaimKind,
        now: datetime,
        expires_at: datetime,
    ) -> ClaimSlot:
        """Only for an eligible operation. Never silently replace an expired lease."""
        if self.active is not None:
            raise OperationError("Claim must be released or recovered first")
        claim = OperationClaim(
            operation_id=self.operation_id,
            claim_id=claim_id,
            worker_id=worker_id,
            kind=kind,
            fence=self.last_fence + 1,
            claimed_at=now,
            heartbeat_at=now,
            expires_at=expires_at,
        )
        return replace(self, last_fence=claim.fence, active=claim)

    def require_current(self, claim: OperationClaim, *, now: datetime) -> None:
        """Compare a worker snapshot with authoritative state, including renewals."""
        if type(claim) is not OperationClaim or self.active != claim or not claim.is_live(now=now):
            raise OperationError("Stale or inactive claim")

    def renew(self, claim: OperationClaim, *, now: datetime, expires_at: datetime) -> ClaimSlot:
        self.require_current(claim, now=now)
        require_utc(expires_at)
        if expires_at <= claim.expires_at:
            raise OperationError("Renewal must extend the lease")
        renewed = replace(claim, heartbeat_at=now, expires_at=expires_at)
        return replace(self, active=renewed)

    def release(self, claim: OperationClaim, *, now: datetime) -> ClaimSlot:
        self.require_current(claim, now=now)
        return replace(self, active=None)

    def expire(self, claim: OperationClaim, *, now: datetime) -> ClaimSlot:
        """Recovery only. The caller must preserve any unresolved effects."""
        require_utc(now)
        if type(claim) is not OperationClaim or self.active != claim or now < claim.expires_at:
            raise OperationError("Expected the current expired claim")
        return replace(self, active=None)
