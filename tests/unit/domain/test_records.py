"""Unit checks for immutable execution, reconciliation and audit records."""

from dataclasses import FrozenInstanceError, fields, replace
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from uuid import UUID

from retryledger.domain.claims import ClaimKind, ClaimSlot, OperationClaim
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.lifecycle import AttemptOutcome, Effect, effect_after_attempt
from retryledger.domain.records import (
    EventKind,
    OperationAttempt,
    OperationEvent,
    ReconciliationAttempt,
    ReconciliationOutcome,
)

START = datetime(2026, 12, 25, tzinfo=UTC)
TICK = timedelta(microseconds=1)
END = START + timedelta(seconds=120)
CLAIM = OperationClaim(
    operation_id=UUID(int=1),
    claim_id=UUID(int=2),
    worker_id=UUID(int=3),
    kind=ClaimKind.EXECUTION,
    fence=4,
    claimed_at=START,
    heartbeat_at=START,
    expires_at=END,
)
LOOKUP = replace(CLAIM, claim_id=UUID(int=4), kind=ClaimKind.RECONCILIATION, fence=5)
RUN = OperationAttempt(attempt_id=UUID(int=5), sequence=1, claim=CLAIM, started_at=START)
CHECK = ReconciliationAttempt(
    attempt_id=UUID(int=6), sequence=1, claim=LOOKUP, started_at=END - TICK
)
EVENT = OperationEvent(
    operation_id=CLAIM.operation_id,
    sequence=1,
    revision=0,
    kind=EventKind.REGISTERED,
    occurred_at=START,
)
UNKNOWN = AttemptOutcome.AMBIGUOUS


def slot(claim: OperationClaim) -> ClaimSlot:
    return ClaimSlot(operation_id=claim.operation_id, last_fence=claim.fence, active=claim)


class AttemptTests(TestCase):
    def test_execution_preserves_earlier_uncertainty(self) -> None:
        for outcome in AttemptOutcome:
            done = RUN.finish(slot(CLAIM), CLAIM, now=START, outcome=outcome)
            self.assertIs(done.outcome, outcome)
            self.assertEqual(done.finished_at, START)
            self.assertIs(effect_after_attempt(Effect.UNRESOLVED, done.outcome), Effect.UNRESOLVED)
            with self.assertRaises(OperationError):
                done.finish(slot(CLAIM), CLAIM, now=START, outcome=UNKNOWN)
        self.assertIsNone(RUN.finished_at)
        self.assertIsNone(RUN.outcome)

    def test_lookup_classification_is_separate(self) -> None:
        for outcome in ReconciliationOutcome:
            done = CHECK.finish(slot(LOOKUP), LOOKUP, now=END - TICK, outcome=outcome)
            self.assertIs(done.outcome, outcome)
            self.assertEqual(done.sequence, 1)
        self.assertIsNone(CHECK.outcome)
        with self.assertRaises(ValidationError):
            CHECK.finish(slot(LOOKUP), LOOKUP, now=END - TICK, outcome=UNKNOWN)
        with self.assertRaises(ValidationError):
            RUN.finish(slot(CLAIM), CLAIM, now=START, outcome=ReconciliationOutcome.MATCHED)

    def test_finish_after_heartbeat(self) -> None:
        renewed = slot(CLAIM).renew(CLAIM, now=START + TICK, expires_at=END + TICK)
        current = renewed.active
        self.assertIsNotNone(current)
        result = RUN.finish(renewed, current, now=END, outcome=UNKNOWN)
        self.assertEqual(result.claim, CLAIM)
        self.assertEqual(result.finished_at, END)
        with self.assertRaises(OperationError):
            RUN.finish(renewed, CLAIM, now=START + TICK, outcome=UNKNOWN)

    def test_expired_results_blocked(self) -> None:
        with self.assertRaises(OperationError):
            RUN.finish(slot(CLAIM), CLAIM, now=END, outcome=UNKNOWN)
        with self.assertRaises(OperationError):
            CHECK.finish(slot(LOOKUP), LOOKUP, now=END, outcome=ReconciliationOutcome.MATCHED)
        self.assertIsNone(RUN.outcome)
        self.assertIsNone(CHECK.outcome)

    def test_different_current_lease_cannot_finish(self) -> None:
        for other in (
            replace(CLAIM, operation_id=UUID(int=10)),
            replace(CLAIM, claim_id=UUID(int=10)),
            replace(CLAIM, worker_id=UUID(int=10)),
            replace(CLAIM, kind=ClaimKind.RECONCILIATION),
            replace(CLAIM, fence=5),
            replace(CLAIM, claimed_at=START - TICK),
            replace(CLAIM, expires_at=END - TICK),
        ):
            with self.assertRaises(OperationError):
                RUN.finish(slot(other), other, now=START, outcome=UNKNOWN)

    def test_time_cannot_move_backwards(self) -> None:
        later = replace(RUN, started_at=START + TICK)
        with self.assertRaises(OperationError):
            later.finish(slot(CLAIM), CLAIM, now=START, outcome=UNKNOWN)
        newer = replace(later, claim=replace(CLAIM, heartbeat_at=START + TICK))
        with self.assertRaises(OperationError):
            newer.finish(slot(CLAIM), CLAIM, now=START + TICK, outcome=UNKNOWN)

    def test_reconstructed_completion_requires_matching_live_lease(self) -> None:
        for lease in (None, CLAIM, replace(CLAIM, worker_id=UUID(int=4), expires_at=END + TICK)):
            with self.assertRaises(ValidationError):
                replace(RUN, outcome=UNKNOWN, finished_at=END, finished_under=lease)
        renewed = replace(CLAIM, heartbeat_at=END - TICK, expires_at=END + TICK)
        done = replace(RUN, outcome=UNKNOWN, finished_at=END, finished_under=renewed)
        self.assertEqual(done.finished_under, renewed)
        with self.assertRaises(ValidationError):
            replace(done, outcome=None)
        with self.assertRaises(ValidationError):
            replace(RUN, finished_under=CLAIM)

    def test_invalid_attempt(self) -> None:
        for name, value in (
            ("sequence", 0),
            ("sequence", True),
            ("attempt_id", UUID(int=0)),
            ("claim", None),
            ("claim", LOOKUP),
            ("started_at", START - TICK),
            ("started_at", END),
            ("finished_at", START),
            ("outcome", UNKNOWN),
        ):
            with self.assertRaises(ValidationError):
                replace(RUN, **{name: value})
        with self.assertRaises(ValidationError):
            replace(RUN, outcome=UNKNOWN, finished_at=START - TICK)
        with self.assertRaises(ValidationError):
            replace(CHECK, claim=CLAIM)


class EventTests(TestCase):
    def test_minimal_audit_schema(self) -> None:
        """SEC-QA-016: no raw payloads, credential fields or free-form messages."""
        self.assertEqual(
            {field.name for field in fields(EVENT)},
            {"operation_id", "sequence", "revision", "kind", "occurred_at", "attempt_id"},
        )
        for item in (EVENT, RUN, CHECK):
            with self.assertRaises(FrozenInstanceError):
                item.sequence = 2
        with self.assertRaises(TypeError):
            replace(EVENT, payload="unexpected")

    def test_attempt_events_are_attributed(self) -> None:
        for kind in EventKind:
            if kind.name.startswith(("EXECUTION_", "RECONCILIATION_")):
                with self.assertRaises(ValidationError):
                    replace(EVENT, kind=kind)
                event = replace(EVENT, kind=kind, attempt_id=RUN.attempt_id)
            else:
                event = replace(EVENT, kind=kind)
            self.assertIs(event.kind, kind)

    def test_invalid_audit_data(self) -> None:
        for name, value in (
            ("operation_id", UUID(int=0)),
            ("sequence", 0),
            ("revision", -1),
            ("kind", "unexpected"),
            ("occurred_at", START.replace(tzinfo=None)),
            ("attempt_id", UUID(int=0)),
        ):
            with self.assertRaises(ValidationError) as caught:
                replace(EVENT, **{name: value})
            self.assertNotIn("unexpected", str(caught.exception))
