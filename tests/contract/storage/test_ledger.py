"""Ledger behavior across independent opens. No provider, network or live credentials."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import UUID

from retryledger.domain.claims import ClaimKind, OperationClaim
from retryledger.domain.errors import OperationConflict, OperationError, ValidationError
from retryledger.domain.evidence import (
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.operation import Operation, ProviderReference
from retryledger.domain.records import EventKind
from retryledger.domain.retry import RetryCheck, RetryPolicy
from retryledger.infrastructure.storage.sqlite import SQLiteLedger
from retryledger.ports.storage import (
    Action,
    Finish,
    Ledger,
    Renew,
    Schedule,
    StaleSnapshot,
    Start,
    StorageIntegrityError,
)

NOW = datetime(2026, 12, 25, tzinfo=UTC)
SEC = timedelta(seconds=1)
KEY = OperationKey("example", "crm", "acct", "key-1")
POLICY = RetryPolicy(allow_protected_replay=True)
REQUEST = dict(operation_type="create", target="orders", payload={"value": 1}, parameters={})


def proposal(
    number: int = 1, key: OperationKey = KEY, policy: RetryPolicy = POLICY, **changes: object
) -> Operation:
    return Operation(
        operation_id=UUID(int=number),
        correlation_id=UUID(int=number + 1000),
        intent=OperationIntent(key=key, **(REQUEST | changes)),
        registered_at=NOW,
        policy=policy,
    )


def owner(op: Operation) -> OperationClaim:
    if op.claim is None:
        raise AssertionError("A live attempt was expected")
    return op.claim


class LedgerContract(TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ledger.db"
        self.now = NOW
        self.db = self.open_ledger(create=True)
        self.pending = self.db.register(proposal()).operation

    def open_ledger(self, *, create: bool = False) -> Ledger:
        return SQLiteLedger(self.path, create=create, clock=lambda: self.now)

    def restart(self, op: Operation) -> Operation:
        self.db = self.open_ledger()
        restored = self.db.get(op.operation_id)
        self.assertEqual(op, restored)
        self.assertEqual(op, self.db.find(op.intent.identity.key))
        self.assertIsNotNone(restored)
        return restored

    def approval(self, op: Operation) -> RetryCheck:
        return RetryCheck(
            binding=op.retry_binding(),
            checked_at=self.now,
            valid_until=self.now + 90 * SEC,
            retry_permitted=True,
            in_flight_safe=True,
            retained_until=self.now + 80 * SEC,
        )

    def begin(self, op: Operation, *, lookup: bool = False) -> Operation:
        check = self.approval(op) if op.state is State.RETRY_SCHEDULED else None
        change = Start(
            kind=ClaimKind.RECONCILIATION if lookup else ClaimKind.EXECUTION,
            worker_id=UUID(int=12),
            claim_id=UUID(int=100 + op.revision),
            attempt_id=UUID(int=200 + op.revision),
            expires_at=self.now + 30 * SEC,
            check=check,
        )
        return self.restart(self.db.apply(op, change))

    def finish(
        self,
        op: Operation,
        observation: Observation | None = None,
        source: EvidenceSource = EvidenceSource.RECEIPT,
        *,
        delay: str | None = None,
        reference: str | None = None,
    ) -> Operation:
        proof = None
        if observation is not None:
            proof = OutcomeEvidence(
                binding=op.binding(),
                source=source,
                observation=observation,
                observed_at=self.now,
                expires_at=self.now + 100 * SEC,
            )
        ref = ProviderReference(binding=op.binding(), value=reference) if reference else None
        change = Finish(claim=owner(op), proof=proof, reference=ref, retry_after=delay)
        return self.restart(self.db.apply(op, change))

    def test_registration_duplicate_and_conflict(self) -> None:
        duplicate = self.db.register(proposal(2, policy=RetryPolicy(max_attempts=1)))
        self.assertFalse(duplicate.created)
        self.assertEqual(duplicate.operation, self.pending)
        self.assertIsNone(self.db.get(UUID(int=2)))
        for change in ({"payload": None}, {"operation_type": "delete"}, {"target": "other"}):
            with self.assertRaises(OperationConflict):
                self.db.register(proposal(3, **change))
        same = self.restart(self.pending)
        self.assertEqual(same.revision, 0)
        self.assertEqual(len(same.events), 1)
        expected = (EventKind.REGISTERED, EventKind.DUPLICATE, *([EventKind.CONFLICT] * 3))
        self.assertEqual(self.db.submissions(same.operation_id), expected)

    def test_binary_scope_and_bound_parameters(self) -> None:
        keys = (
            replace(KEY, provider_account="ACCT"),
            replace(KEY, namespace="other"),
            replace(KEY, provider="other"),
            replace(KEY, idempotency_key="x' OR 1=1 --"),
            replace(KEY, idempotency_key="é"),
            replace(KEY, idempotency_key="e\u0301"),
        )
        for index, key in enumerate(keys, 2):
            self.assertIsNone(self.db.find(key))
            self.assertTrue(self.db.register(proposal(index, key)).created)
            self.restart(proposal(index, key))
        with self.assertRaises(StorageIntegrityError):
            self.db.register(proposal(1, replace(KEY, namespace="collision")))
        self.restart(self.pending)

    def test_input_guards(self) -> None:
        with self.assertRaises(ValidationError):
            self.db.find(None)
        with self.assertRaises(ValidationError):
            self.db.get(UUID(int=0))
        with self.assertRaises(ValidationError):
            self.db.apply(None, Action.CANCEL)
        with self.assertRaises(OperationError):
            self.db.apply(self.pending, Action.EXPIRE)
        with self.assertRaises(OperationError):
            self.db.register(self.pending.cancel(now=NOW))
        with self.assertRaises(StaleSnapshot):
            self.db.apply(proposal(5), Action.CANCEL)
        self.now -= SEC
        with self.assertRaises(OperationError):
            self.db.register(proposal(2, replace(KEY, provider="new")))

    def test_completion_reopens_without_another_execution(self) -> None:
        running = self.begin(self.pending)
        done = self.finish(running, Observation.COMPLETION, reference="example_123")
        self.assertEqual(done.result.reference.value, "example_123")
        self.assertIs(done.state, State.SUCCEEDED)
        self.assertEqual(self.db.register(proposal(9)).operation, done)
        self.assertEqual(self.db.due(at=NOW), ())
        with self.assertRaises(OperationError):
            self.begin(done)
        self.assertEqual(self.db.get(done.operation_id), done)

    def test_renewal_invalidates_the_previous_lease_at_equal_revision(self) -> None:
        running = self.begin(self.pending)
        initial = owner(running)
        self.now += SEC
        renewed = self.restart(self.db.apply(running, Renew(initial, NOW + 60 * SEC)))
        self.assertEqual(renewed.revision, running.revision)
        self.assertEqual(renewed.events, running.events)
        with self.assertRaises(StaleSnapshot):
            self.db.apply(running, Finish(claim=initial))
        with self.assertRaises(OperationError):
            self.db.apply(renewed, Finish(claim=initial))
        self.now = initial.expires_at
        self.assertEqual(self.db.due(at=self.now), ())
        self.assertIs(self.finish(renewed, Observation.COMPLETION).state, State.SUCCEEDED)

    def test_interruptions_remain_unknown_and_preserve_fences(self) -> None:
        """DOM-QA-023: simulate two crashed holders without guessing an outcome."""
        running = self.begin(self.pending)
        for fence in (1, 2):
            self.assertEqual(owner(running).fence, fence)
            self.now = owner(running).expires_at
            self.assertEqual(self.db.due(at=self.now), (running.operation_id,))
            with self.assertRaises(OperationError):
                self.finish(running, Observation.COMPLETION)
            lost = self.restart(self.db.apply(running, Action.EXPIRE))
            self.assertIs(lost.state, State.UNKNOWN)
            self.assertIs(lost.effect, Effect.UNRESOLVED)
            with self.assertRaises(OperationError):
                self.begin(lost)
            with self.assertRaises(StaleSnapshot):
                self.db.apply(running, Finish(claim=owner(running)))
            running = self.begin(lost, lookup=True)
        self.assertEqual(owner(running).fence, 3)
        done = self.finish(
            running, Observation.COMPLETION, EvidenceSource.MATCHED_EFFECT, reference="receipt_1"
        )
        self.assertIs(done.state, State.CONFIRMED)
        self.assertEqual(done.result.attempt_count, 1)
        self.assertIsNone(done.attempts[0].outcome)

    def test_schedule_survives_without_resampling(self) -> None:
        candidate = self.finish(self.begin(self.pending), Observation.NONEXECUTION, delay="12")
        self.assertEqual(self.db.due(at=NOW), ())
        scheduled = self.restart(self.db.apply(candidate, Schedule(self.approval(candidate))))
        self.assertEqual(scheduled.next_action_at, NOW + 12 * SEC)
        self.now += 11 * SEC
        with self.assertRaises(OperationError):
            self.begin(scheduled)
        self.now += SEC
        self.assertEqual(self.db.due(at=self.now), (candidate.operation_id,))
        second = self.begin(scheduled)
        self.db.require_dispatch(
            second, owner(second), key=KEY, check=self.approval(second), **REQUEST
        )
        self.assertEqual(second.result.attempt_count, 2)
        self.assertIs(self.finish(second, Observation.COMPLETION).state, State.SUCCEEDED)

    def test_protected_replay_retains_uncertainty(self) -> None:
        unknown = self.finish(self.begin(self.pending), delay="4")
        with self.assertRaises(OperationError):
            self.begin(unknown, lookup=True)
        self.now += 4 * SEC
        candidate = self.finish(
            self.begin(unknown, lookup=True),
            Observation.REPLAY_PROTECTION,
            EvidenceSource.IDEMPOTENCY_RECORD,
        )
        plan = self.restart(self.db.apply(candidate, Schedule(self.approval(candidate))))
        self.now = plan.next_action_at
        replay = self.begin(plan)
        with self.assertRaises(OperationError):
            self.db.require_dispatch(
                replay, owner(replay), key=KEY, check=self.approval(replay), **REQUEST
            )
        self.db.require_dispatch(
            replay,
            owner(replay),
            key=KEY,
            check=self.approval(replay),
            arrival_deadline=self.now + SEC,
            **REQUEST,
        )
        possible = self.finish(replay, Observation.COMPLETION)
        self.assertIs(possible.state, State.UNKNOWN)
        denied = self.finish(self.begin(possible, lookup=True), Observation.NONEXECUTION)
        self.assertIs(denied.state, State.MANUAL_REVIEW)
        self.assertIs(denied.effect, Effect.UNRESOLVED)
        self.assertEqual(len(denied.evidence), 3)
        with self.assertRaises(OperationError):
            self.db.apply(denied, Action.CANCEL)

    def test_expired_schedule_and_review(self) -> None:
        candidate = self.finish(self.begin(self.pending), Observation.NONEXECUTION)
        plan = self.restart(self.db.apply(candidate, Schedule(self.approval(candidate))))
        self.now += 90 * SEC
        with self.assertRaises(OperationError):
            self.begin(plan)
        review = self.restart(self.db.apply(plan, Action.EXPIRE_RETRY))
        self.assertIs(review.state, State.MANUAL_REVIEW)
        fresh = self.db.register(proposal(2, replace(KEY, provider="other"))).operation
        unsure = self.finish(self.begin(fresh))
        self.assertIs(self.db.apply(unsure, Action.REQUEST_REVIEW).state, State.MANUAL_REVIEW)

    def test_multiple_revisions_in_one_transaction(self) -> None:
        key = replace(KEY, idempotency_key="once")
        pending = self.db.register(proposal(2, key, RetryPolicy(max_attempts=1))).operation
        done = self.finish(self.begin(pending), Observation.NONEXECUTION)
        self.assertIs(done.state, State.FAILED)
        self.assertEqual([e.revision for e in done.events], [0, 1, 1, 2, 3])
        self.assertEqual(self.db.register(proposal(3, key)).operation, done)

    def test_due_order_bounds_and_cancel(self) -> None:
        for number in (4, 3, 2):
            self.db.register(proposal(number, replace(KEY, idempotency_key=str(number))))
        self.assertEqual(self.db.due(at=NOW, limit=2), (UUID(int=1), UUID(int=2)))
        for limit in (False, 0, 101):
            with self.assertRaises(ValidationError):
                self.db.due(at=NOW, limit=limit)
        cancelled = self.restart(self.db.apply(self.pending, Action.CANCEL))
        self.assertIs(cancelled.state, State.CANCELLED)
        self.assertNotIn(cancelled.operation_id, self.db.due(at=NOW))

    def test_dispatch_reloads_the_authoritative_lease(self) -> None:
        running = self.begin(self.pending)
        claim = owner(running)
        self.db.require_dispatch(running, claim, key=KEY, **REQUEST)
        with self.assertRaises(OperationError):
            self.db.require_dispatch(running, claim, key=replace(KEY, provider="other"), **REQUEST)
        self.now += SEC
        later = self.db.apply(running, Renew(claim, self.now + 100 * SEC))
        with self.assertRaises(StaleSnapshot):
            self.db.require_dispatch(running, claim, key=KEY, **REQUEST)
        with self.assertRaises(OperationError):
            self.db.require_dispatch(later, claim, key=KEY, **REQUEST)
        self.db.require_dispatch(later, owner(later), key=KEY, **REQUEST)
