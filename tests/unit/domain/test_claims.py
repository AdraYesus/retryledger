"""Local portion of DOM-QA-010/011/023 and REL-QA-003/004."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from unittest import TestCase
from uuid import UUID

from retryledger.domain.claims import ClaimKind, ClaimSlot, OperationClaim
from retryledger.domain.errors import OperationError, ValidationError

START = datetime(2026, 12, 25, tzinfo=UTC)
TICK = timedelta(microseconds=1)
END = START + timedelta(seconds=120)
EMPTY = ClaimSlot(operation_id=UUID(int=1))
LEASE = OperationClaim(
    operation_id=EMPTY.operation_id,
    claim_id=UUID(int=2),
    worker_id=UUID(int=3),
    kind=ClaimKind.EXECUTION,
    fence=1,
    claimed_at=START,
    heartbeat_at=START,
    expires_at=END,
)
BUSY = ClaimSlot(operation_id=EMPTY.operation_id, last_fence=1, active=LEASE)


def acquire(slot: ClaimSlot, now: datetime = START) -> ClaimSlot:
    return slot.acquire(
        claim_id=LEASE.claim_id,
        worker_id=LEASE.worker_id,
        kind=LEASE.kind,
        now=now,
        expires_at=now + (END - START),
    )


class ClaimTests(TestCase):
    def test_acquisition_and_fence_retention(self) -> None:
        self.assertEqual(acquire(EMPTY), BUSY)
        released = BUSY.release(LEASE, now=START)
        self.assertIsNone(released.active)
        self.assertEqual(released.last_fence, 1)
        self.assertEqual(acquire(released).active, replace(LEASE, fence=2))
        self.assertIsNone(EMPTY.active)
        self.assertEqual(BUSY.active, LEASE)
        with self.assertRaises(FrozenInstanceError):
            LEASE.fence = 7

    def test_expiry_requires_explicit_recovery(self) -> None:
        for now in (START, END - TICK, END, END + TICK):
            with self.assertRaises(OperationError):
                acquire(BUSY, now)
        with self.assertRaises(OperationError):
            BUSY.expire(LEASE, now=END - TICK)
        vacant = BUSY.expire(LEASE, now=END)
        self.assertIsNone(vacant.active)
        self.assertEqual(vacant.last_fence, 1)
        with self.assertRaises(OperationError):
            vacant.expire(LEASE, now=END)
        with self.assertRaises(OperationError):
            BUSY.expire(replace(LEASE, fence=2), now=END)

    def test_lease_boundaries(self) -> None:
        for now in (START, END - TICK):
            BUSY.require_current(LEASE, now=now)
        for now in (START - TICK, END, END + TICK):
            with self.assertRaises(OperationError):
                BUSY.release(LEASE, now=now)
            with self.assertRaises(OperationError):
                BUSY.renew(LEASE, now=now, expires_at=END + TICK)

    def test_heartbeat_prevents_rollback_and_stale_renewal(self) -> None:
        now = START + TICK
        slot = BUSY.renew(LEASE, now=now, expires_at=END + TICK)
        fresh = replace(LEASE, heartbeat_at=now, expires_at=END + TICK)
        self.assertEqual(slot.active, fresh)
        slot.require_current(fresh, now=END)
        with self.assertRaises(OperationError):
            slot.require_current(fresh, now=START)
        with self.assertRaises(OperationError):
            slot.require_current(LEASE, now=now)
        with self.assertRaises(OperationError):
            slot.expire(LEASE, now=END)
        for expiry in (END, END - TICK):
            with self.assertRaises(OperationError):
                BUSY.renew(LEASE, now=now, expires_at=expiry)

    def test_wrong_owner_or_fence(self) -> None:
        for candidate in (
            None,
            replace(LEASE, worker_id=UUID(int=9)),
            replace(LEASE, operation_id=UUID(int=9)),
            replace(LEASE, claim_id=UUID(int=9)),
            replace(LEASE, kind=ClaimKind.RECONCILIATION),
            replace(LEASE, fence=2),
        ):
            with self.assertRaises(OperationError):
                BUSY.require_current(candidate, now=START)
        with self.assertRaises(OperationError):
            EMPTY.require_current(LEASE, now=START)

    def test_invalid_claims(self) -> None:
        for name, value in (
            ("worker_id", UUID(int=0)),
            ("operation_id", 1),
            ("claim_id", "id"),
            ("kind", "execution"),
            ("fence", True),
            ("fence", 0),
            ("claimed_at", START + TICK),
            ("heartbeat_at", END),
            ("expires_at", START),
        ):
            with self.assertRaises(ValidationError):
                replace(LEASE, **{name: value})

    def test_invalid_slot(self) -> None:
        for name, value in (
            ("operation_id", UUID(int=0)),
            ("last_fence", -1),
            ("last_fence", False),
            ("last_fence", 2),
            ("active", "lease"),
            ("active", replace(LEASE, operation_id=UUID(int=4))),
        ):
            with self.assertRaises(ValidationError):
                replace(BUSY, **{name: value})

    def test_clock_normalization(self) -> None:
        for value in (START.replace(tzinfo=None), START.astimezone(timezone(timedelta(hours=3)))):
            for name in ("claimed_at", "heartbeat_at", "expires_at"):
                with self.assertRaises(ValidationError):
                    replace(LEASE, **{name: value})
            with self.assertRaises(ValidationError):
                BUSY.expire(LEASE, now=value)
            with self.assertRaises(ValidationError):
                BUSY.renew(LEASE, now=START, expires_at=value)
            with self.assertRaises(ValidationError):
                LEASE.is_live(now=value)
