"""Offline aggregate scenarios. Storage concurrency and live providers are out of scope."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from uuid import UUID

from retryledger.domain.claims import ClaimKind, OperationClaim
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import (
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import AttemptOutcome, Effect, State
from retryledger.domain.operation import Operation, ProviderReference
from retryledger.domain.records import EventKind, ReconciliationOutcome

NOW = datetime(2026, 12, 25, tzinfo=UTC)
TICK = timedelta(microseconds=1)
LEASE = timedelta(seconds=120)
KEY = OperationKey("shop", "crm", "account-a", "order-17")


def intent(key: OperationKey = KEY) -> OperationIntent:
    return OperationIntent(
        key=key, operation_type="create", target="orders", payload={"sku": 1}, parameters={}
    )


NEW = Operation(
    operation_id=UUID(int=1), correlation_id=UUID(int=2), intent=intent(), registered_at=NOW
)


def start(
    op: Operation = NEW, kind: ClaimKind = ClaimKind.EXECUTION, now: datetime = NOW
) -> Operation:
    return op.start(
        kind=kind,
        claim_id=UUID(int=100 + op.revision),
        worker_id=UUID(int=3),
        attempt_id=UUID(int=200 + op.revision),
        now=now,
        expires_at=now + LEASE,
    )


def active(op: Operation) -> OperationClaim:
    claim = op.claim
    if claim is None:
        raise AssertionError("Expected active claim")
    return claim


def proof(
    op: Operation,
    observation: Observation = Observation.COMPLETION,
    source: EvidenceSource = EvidenceSource.RECEIPT,
) -> OutcomeEvidence:
    return OutcomeEvidence(
        binding=op.binding(),
        observation=observation,
        source=source,
        observed_at=active(op).claimed_at,
        expires_at=active(op).expires_at,
    )


RUN = start()
UNKNOWN = RUN.finish(active(RUN), now=NOW)
LOOKUP = start(UNKNOWN, ClaimKind.RECONCILIATION)


class OperationTests(TestCase):
    def test_registration(self) -> None:
        """DOM-QA-001: a pending operation carries no claim and no attempt."""
        self.assertIs(NEW.state, State.PENDING)
        self.assertIs(NEW.effect, Effect.VERIFIED_NO_EFFECT)
        self.assertEqual(NEW.revision, 0)
        self.assertEqual(NEW.result.attempt_count, 0)
        self.assertEqual(NEW.result.reconciliation_count, 0)
        self.assertIsNone(NEW.claim)
        self.assertIsNone(NEW.result.completed_at)
        self.assertEqual(NEW.events[0].kind, EventKind.REGISTERED)
        self.assertEqual(NEW.result.correlation_id, NEW.correlation_id)
        with self.assertRaises(OperationError):
            NEW.binding()
        for name, value in (
            ("intent", None),
            ("operation_id", UUID(int=0)),
            ("correlation_id", UUID(int=0)),
            ("registered_at", NOW.replace(tzinfo=None)),
        ):
            with self.assertRaises(ValidationError):
                values = {
                    "operation_id": NEW.operation_id,
                    "correlation_id": NEW.correlation_id,
                    "intent": NEW.intent,
                    "registered_at": NOW,
                }
                values[name] = value
                Operation(**values)

    def test_generic_replace_cannot_reset_history(self) -> None:
        done = RUN.finish(active(RUN), now=NOW, proof=proof(RUN))
        self.assertEqual(done.created_at, NOW)
        with self.assertRaises((TypeError, ValueError)):
            replace(done)
        self.assertIs(done.state, State.SUCCEEDED)

    def test_immutable_history(self) -> None:
        self.assertEqual(len(NEW.events), 1)
        self.assertEqual(RUN.events[:1], NEW.events)
        self.assertEqual(RUN.events[-1].attempt_id, RUN.attempts[0].attempt_id)
        self.assertEqual(RUN.events[1].kind, EventKind.CLAIM_ACQUIRED)
        self.assertEqual(RUN.events[2].kind, EventKind.EXECUTION_STARTED)
        self.assertIsNone(RUN.attempts[0].outcome)
        self.assertIs(RUN.effect, Effect.UNRESOLVED)
        self.assertIs(UNKNOWN.attempts[0].outcome, AttemptOutcome.AMBIGUOUS)
        for item, name in ((RUN, "_history"), (RUN.result, "state")):
            with self.assertRaises(FrozenInstanceError):
                setattr(item, name, None)
        with self.assertRaises((TypeError, ValueError)):
            replace(RUN, registered_at=NOW, _history=NEW._history)

    def test_direct_success_and_minimal_reference(self) -> None:
        ref = ProviderReference(binding=RUN.binding(), value="receipt_88")
        done = RUN.finish(active(RUN), now=NOW + TICK, proof=proof(RUN), reference=ref)
        self.assertIs(done.state, State.SUCCEEDED)
        self.assertIs(done.effect, Effect.VERIFIED_COMPLETION)
        self.assertIsNone(done.claim)
        self.assertEqual(done.result.completed_at, NOW + TICK)
        self.assertEqual(done.evidence, (proof(RUN),))
        self.assertEqual(done.result.reference, ref)
        for value in ("receipt_88", "order-17", "account-a"):
            self.assertNotIn(value, repr(done.result))
            self.assertNotIn(value, repr(done))
        self.assertEqual(done.attempts[0].finished_under, active(RUN))

    def test_invalid_references(self) -> None:
        for value in ("", 1, "a/b", "two words", "a" * 129):
            with self.assertRaises(ValidationError):
                ProviderReference(binding=RUN.binding(), value=value)
        with self.assertRaises(ValidationError):
            ProviderReference(binding=None, value="id")
        ref = ProviderReference(binding=RUN.binding(), value="id")
        for record in (
            None,
            proof(RUN, Observation.NONEXECUTION),
            proof(RUN, source=EvidenceSource.ASSUMPTION),
        ):
            with self.assertRaises(OperationError):
                RUN.finish(active(RUN), now=NOW, proof=record, reference=ref)
        with self.assertRaises(OperationError):
            LOOKUP.finish(active(LOOKUP), now=NOW, proof=proof(LOOKUP), reference=ref)

    def test_wrong_evidence_scope(self) -> None:
        """SEC-QA-012: an account, revision or attempt mismatch must fail closed."""
        scope = RUN.binding()
        other = intent(replace(KEY, provider_account="account-b"))
        for bad in (
            replace(scope, identity=other.identity),
            replace(scope, revision=0),
            replace(scope, operation_id=UUID(int=7)),
            replace(scope, attempt_id=None),
            replace(scope, attempt_id=UUID(int=42)),
        ):
            with self.assertRaises(OperationError):
                RUN.finish(active(RUN), now=NOW, proof=replace(proof(RUN), binding=bad))
        scoped = replace(LOOKUP.binding(), attempt_id=RUN.attempts[0].attempt_id)
        with self.assertRaises(OperationError):
            LOOKUP.finish(active(LOOKUP), now=NOW, proof=replace(proof(LOOKUP), binding=scoped))

    def test_evidence_window(self) -> None:
        receipt = proof(RUN)
        for bad in (
            replace(receipt, observed_at=NOW - TICK),
            replace(receipt, observed_at=NOW + TICK * 2),
            replace(receipt, expires_at=NOW + TICK),
            "invalid",
        ):
            with self.assertRaises(OperationError):
                RUN.finish(active(RUN), now=NOW + TICK, proof=bad)
        self.assertEqual(RUN.evidence, ())
        self.assertIsNotNone(RUN.claim)

    def test_unknown_cannot_be_replayed(self) -> None:
        """DOM-QA-007/020: missing response permits lookup, never blind execution."""
        self.assertIs(UNKNOWN.state, State.UNKNOWN)
        self.assertIs(UNKNOWN.effect, Effect.UNRESOLVED)
        self.assertIsNone(UNKNOWN.claim)
        for op in (RUN, UNKNOWN, LOOKUP):
            with self.assertRaises(OperationError):
                start(op)
            with self.assertRaises(OperationError):
                op.cancel(now=NOW)
        with self.assertRaises(OperationError):
            start(NEW, ClaimKind.RECONCILIATION)

    def test_verified_nonexecution(self) -> None:
        """DOM-QA-008: nonexecution still requires a policy before replay."""
        for op in (RUN, LOOKUP):
            checked = op.finish(active(op), now=NOW, proof=proof(op, Observation.NONEXECUTION))
            self.assertIs(checked.state, State.RETRYABLE)
            self.assertIs(checked.effect, Effect.VERIFIED_NO_EFFECT)
            with self.assertRaises(OperationError):
                start(checked)
            self.assertIs(checked.cancel(now=NOW).state, State.CANCELLED)

    def test_replay_protection_is_not_nonexecution(self) -> None:
        """CLR-001: a retained key cannot settle an uncertain effect."""
        record = proof(LOOKUP, Observation.REPLAY_PROTECTION, EvidenceSource.IDEMPOTENCY_RECORD)
        checked = LOOKUP.finish(active(LOOKUP), now=NOW, proof=record)
        self.assertIs(checked.state, State.RETRYABLE)
        self.assertIs(checked.effect, Effect.UNRESOLVED)
        self.assertIs(checked.reconciliations[0].outcome, ReconciliationOutcome.SAFE_TO_RETRY)
        with self.assertRaises(OperationError):
            checked.cancel(now=NOW)
        with self.assertRaises(OperationError):
            start(checked)
        review = checked.request_review(now=NOW)
        self.assertIs(review.state, State.MANUAL_REVIEW)
        self.assertIs(review.effect, Effect.UNRESOLVED)
        with self.assertRaises(OperationError):
            review.cancel(now=NOW)

    def test_weak_observations_remain_unknown(self) -> None:
        """DOM-QA-009/019: no proof from absence or indirect search."""
        for origin in (
            EvidenceSource.BUSINESS_KEY,
            EvidenceSource.INDIRECT_SEARCH,
            EvidenceSource.ASSUMPTION,
        ):
            for observation in (Observation.COMPLETION, Observation.NONEXECUTION):
                for op in (RUN, LOOKUP):
                    record = proof(op, observation, origin)
                    checked = op.finish(active(op), now=NOW, proof=record)
                    self.assertIs(checked.state, State.UNKNOWN)
                    self.assertIs(checked.effect, Effect.UNRESOLVED)
        record = proof(LOOKUP, Observation.NONEXECUTION, EvidenceSource.MATCHED_EFFECT)
        checked = LOOKUP.finish(active(LOOKUP), now=NOW, proof=record)
        self.assertIs(checked.state, State.UNKNOWN)

    def test_reconciliation_provenance(self) -> None:
        for source in (EvidenceSource.RECEIPT, EvidenceSource.MATCHED_EFFECT):
            record = proof(LOOKUP, source=source)
            self.assertIsNone(record.binding.attempt_id)
            done = LOOKUP.finish(active(LOOKUP), now=NOW, proof=record)
            self.assertIs(done.state, State.CONFIRMED)
            self.assertIs(done.effect, Effect.VERIFIED_COMPLETION)
            self.assertIs(done.reconciliations[0].outcome, ReconciliationOutcome.MATCHED)
            self.assertEqual(done.result.attempt_count, 1)
            self.assertEqual(done.result.reconciliation_count, 1)
            self.assertEqual(done.revision, 4)
            self.assertEqual([e.sequence for e in done.events], list(range(1, 8)))
            self.assertEqual([e.revision for e in done.events], [0, 1, 1, 2, 3, 3, 4])

    def test_partial_and_conflict_require_review(self) -> None:
        """REL-QA-020: neither partial nor conflicting evidence confirms success."""
        for op in (RUN, LOOKUP):
            for observation in (Observation.PARTIAL, Observation.CONFLICTING):
                checked = op.finish(active(op), now=NOW, proof=proof(op, observation))
                self.assertIs(checked.state, State.MANUAL_REVIEW)
                self.assertIs(checked.effect, Effect.UNRESOLVED)
                self.assertIs(checked.events[-1].kind, EventKind.REVIEW_REQUIRED)
                self.assertIsNone(checked.result.completed_at)

    def test_unsupported_reconciliation(self) -> None:
        checked = LOOKUP.finish(active(LOOKUP), now=NOW)
        self.assertIs(checked.state, State.MANUAL_REVIEW)
        self.assertIs(checked.reconciliations[0].outcome, ReconciliationOutcome.UNSUPPORTED)

    def test_expired_claim_and_late_success(self) -> None:
        """DOM-QA-010/011/023: expiry and late results never settle a write."""
        for op in (RUN, LOOKUP):
            owner = active(op)
            expired = op.expire(owner, now=owner.expires_at)
            self.assertIs(expired.state, State.UNKNOWN)
            self.assertIs(expired.effect, Effect.UNRESOLVED)
            self.assertIs(expired.events[-1].kind, EventKind.CLAIM_EXPIRED)
            self.assertIsNone(expired.claim)
            retry = start(expired, ClaimKind.RECONCILIATION, owner.expires_at)
            self.assertEqual(active(retry).fence, owner.fence + 1)
            with self.assertRaises(OperationError):
                retry.finish(owner, now=owner.expires_at, proof=proof(op))
            with self.assertRaises(OperationError):
                expired.cancel(now=owner.expires_at)
            with self.assertRaises(OperationError):
                start(expired, now=owner.expires_at)

    def test_renewal_requires_current_snapshot(self) -> None:
        first = active(RUN)
        later = RUN.renew(first, now=NOW + TICK, expires_at=NOW + LEASE * 2)
        self.assertEqual(later.revision, RUN.revision)
        self.assertEqual(later.events, RUN.events)
        with self.assertRaises(OperationError):
            later.finish(first, now=NOW + TICK)
        done = later.finish(active(later), now=first.expires_at, proof=proof(later))
        self.assertIs(done.state, State.SUCCEEDED)
        self.assertEqual(done.attempts[0].finished_under, active(later))

    def test_duplicate_attempt_or_claim_rejected(self) -> None:
        for claim_id, attempt_id in ((100, 999), (999, 200)):
            with self.assertRaises(OperationError):
                UNKNOWN.start(
                    kind=ClaimKind.RECONCILIATION,
                    claim_id=UUID(int=claim_id),
                    attempt_id=UUID(int=attempt_id),
                    worker_id=UUID(int=9),
                    now=NOW,
                    expires_at=NOW + LEASE,
                )

    def test_exhausted_lookups_preserve_uncertainty(self) -> None:
        for expire in (True, False):
            current = UNKNOWN
            clock = NOW
            for number in range(1, 6):
                op = start(current, ClaimKind.RECONCILIATION, clock)
                self.assertEqual(op.reconciliations[-1].sequence, number)
                if expire:
                    clock += LEASE
                    current = op.expire(active(op), now=clock)
                else:
                    record = proof(op, Observation.INCONCLUSIVE)
                    current = op.finish(active(op), now=clock, proof=record)
                self.assertIs(current.state, State.UNKNOWN if number < 5 else State.MANUAL_REVIEW)
            self.assertEqual(current.result.reconciliation_count, 5)
            self.assertIs(current.effect, Effect.UNRESOLVED)
            with self.assertRaises(OperationError):
                start(current, ClaimKind.RECONCILIATION, clock)

    def test_terminal_operations_do_not_reopen(self) -> None:
        for op in (
            NEW.cancel(now=NOW),
            RUN.finish(active(RUN), now=NOW, proof=proof(RUN)),
            LOOKUP.finish(active(LOOKUP), now=NOW, proof=proof(LOOKUP)),
        ):
            self.assertEqual(op.result.completed_at, NOW)
            with self.assertRaises(OperationError):
                start(op)
            with self.assertRaises(OperationError):
                op.request_review(now=NOW)
            with self.assertRaises(OperationError):
                op.cancel(now=NOW)

    def test_clock_rollback(self) -> None:
        with self.assertRaises(OperationError):
            NEW.cancel(now=NOW - TICK)
        with self.assertRaises(OperationError):
            start(now=NOW - TICK)
