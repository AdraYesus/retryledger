"""CLR-001 and retry authorization paths through the immutable operation aggregate."""

import copy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import product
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
from retryledger.domain.operation import Operation
from retryledger.domain.records import EventKind, ReconciliationOutcome
from retryledger.domain.retry import RetryCheck, RetryPolicy

NOW = datetime(2026, 12, 25, tzinfo=UTC)
SEC = timedelta(seconds=1)
TICK = timedelta(microseconds=1)
KEY = OperationKey("example", "crm", "account-1", "job-17")
REQUEST = dict(key=KEY, operation_type="create", target="orders", payload={"id": 1}, parameters={})
DEFAULT_POLICY = RetryPolicy()
PROTECTED = RetryPolicy(allow_protected_replay=True)


def registration(policy: RetryPolicy = DEFAULT_POLICY) -> Operation:
    return Operation(
        operation_id=UUID(int=1),
        correlation_id=UUID(int=2),
        intent=OperationIntent(**REQUEST),
        registered_at=NOW,
        policy=policy,
    )


def active(op: Operation) -> OperationClaim:
    if op.claim is None:
        raise AssertionError("Expected a live lease")
    return op.claim


def begin(
    op: Operation, now: datetime = NOW, check: RetryCheck | None = None, *, lookup: bool = False
) -> Operation:
    return op.start(
        kind=ClaimKind.RECONCILIATION if lookup else ClaimKind.EXECUTION,
        worker_id=UUID(int=3),
        claim_id=UUID(int=100 + op.revision),
        attempt_id=UUID(int=200 + op.revision),
        now=now,
        expires_at=now + 600 * SEC,
        check=check,
    )


def finish(
    op: Operation,
    observation: Observation = Observation.NONEXECUTION,
    *,
    source: EvidenceSource = EvidenceSource.RECEIPT,
    at: datetime = NOW,
    lifetime: timedelta = 300 * SEC,
    header: str | None = None,
) -> Operation:
    record = OutcomeEvidence(
        binding=op.binding(),
        source=source,
        observation=observation,
        observed_at=at,
        expires_at=at + lifetime,
    )
    return op.finish(active(op), now=at, proof=record, retry_after=header)


def approval(op: Operation, now: datetime = NOW) -> RetryCheck:
    return RetryCheck(
        binding=op.retry_binding(),
        checked_at=now,
        valid_until=now + 500 * SEC,
        retry_permitted=True,
        in_flight_safe=True,
        retained_until=now + 400 * SEC,
    )


def protected_candidate(policy: RetryPolicy = PROTECTED) -> Operation:
    running = begin(registration(policy))
    unknown = running.finish(active(running), now=NOW)
    lookup = begin(unknown, lookup=True)
    return finish(lookup, Observation.REPLAY_PROTECTION, source=EvidenceSource.IDEMPOTENCY_RECORD)


def schedule(op: Operation, now: datetime = NOW) -> Operation:
    return op.schedule_retry(now=now, check=approval(op, now), draw=lambda _: 0)


def retry(op: Operation, now: datetime = NOW) -> Operation:
    planned = schedule(op, now)
    return begin(planned, now, approval(planned, now))


FIRST = begin(registration())
KNOWN = finish(FIRST)
PLAN = schedule(KNOWN)
SECOND = begin(PLAN, check=approval(PLAN))


class AggregateRetryTests(TestCase):
    def test_first_dispatch_checks_live_claim_and_payload(self) -> None:
        FIRST.require_dispatch(active(FIRST), now=NOW, **REQUEST)
        with self.assertRaises(OperationError):
            PLAN.require_dispatch(active(FIRST), now=NOW, **REQUEST)
        with self.assertRaises(OperationError):
            FIRST.require_dispatch(active(FIRST), now=active(FIRST).expires_at, **REQUEST)
        with self.assertRaises(OperationError):
            FIRST.retry_binding()
        with self.assertRaises(OperationError):
            registration().retry_binding()
        with self.assertRaises(ValidationError):
            registration(None)

    def test_known_failure_to_success(self) -> None:
        """DOM-QA-024: one due time and a new attempt only when the schedule is claimed."""
        self.assertIs(PLAN.state, State.RETRY_SCHEDULED)
        self.assertEqual(PLAN.result.next_action_at, NOW)
        self.assertEqual(PLAN.result.attempt_count, 1)
        self.assertEqual(PLAN.events[-2].kind, EventKind.RETRY_AUTHORIZED)
        self.assertEqual(PLAN.events[-1].kind, EventKind.RETRY_SCHEDULED)
        self.assertEqual(PLAN.revision, KNOWN.revision + 1)
        self.assertIsNone(SECOND.next_action_at)
        self.assertEqual(active(SECOND).fence, 2)
        self.assertEqual(SECOND.attempts[-1].sequence, 2)
        SECOND.require_dispatch(active(SECOND), now=NOW, check=approval(SECOND), **REQUEST)
        done = finish(SECOND, Observation.COMPLETION)
        self.assertIs(done.state, State.SUCCEEDED)
        self.assertEqual(done.result.attempt_count, 2)
        self.assertIs(done.effect, Effect.VERIFIED_COMPLETION)
        self.assertEqual(len(done.evidence), 2)
        self.assertEqual(done.events[: len(PLAN.events)], PLAN.events)

    def test_retry_recomputes_business_fingerprint(self) -> None:
        """SEC-QA-004/012: no mismatched replay, even with a valid provider check."""
        for name, value in (
            ("key", replace(KEY, namespace="other")),
            ("key", replace(KEY, provider_account="account-2")),
            ("key", replace(KEY, idempotency_key="job-18")),
            ("key", replace(KEY, provider="alternate")),
            ("operation_type", "update"),
            ("target", "other"),
            ("payload", None),
            ("payload", {"id": True}),
            ("parameters", {"id": 1}),
        ):
            request = {**REQUEST, name: value}
            with self.assertRaises(OperationError):
                SECOND.require_dispatch(active(SECOND), now=NOW, check=approval(SECOND), **request)

    def test_reject_early_repeated_or_unapproved_execution(self) -> None:
        """REL-QA-018: prevent early sends and repeated schedule draws."""
        planned = KNOWN.schedule_retry(now=NOW, check=approval(KNOWN), draw=lambda stop: stop - 1)
        self.assertEqual(planned.next_action_at, NOW + SEC)
        with self.assertRaises(OperationError):
            begin(planned, NOW + SEC - TICK, approval(planned))
        with self.assertRaises(OperationError):
            begin(planned, NOW + SEC)
        with self.assertRaises(OperationError):
            planned.schedule_retry(now=NOW, check=approval(planned))
        with self.assertRaises(OperationError):
            KNOWN.schedule_retry(now=NOW - TICK, check=approval(KNOWN))
        with self.assertRaises(OperationError):
            begin(KNOWN, NOW, approval(KNOWN))
        self.assertIs(begin(planned, NOW + SEC, approval(planned)).state, State.EXECUTING)

    def test_retry_after_lower_bound(self) -> None:
        """REL-QA-012: a 120 second floor survives a 60 second backoff cap."""
        candidate = finish(FIRST, header="120")
        plan = schedule(candidate, NOW + 30 * SEC)
        self.assertEqual(plan.next_action_at, NOW + 120 * SEC)
        with self.assertRaises(OperationError):
            begin(plan, NOW + 119 * SEC, approval(plan, NOW + 119 * SEC))
        due = NOW + 120 * SEC
        self.assertIs(begin(plan, due, approval(plan, due)).state, State.EXECUTING)
        unknown = FIRST.finish(active(FIRST), now=NOW, retry_after="120")
        self.assertEqual(unknown.next_action_at, due)
        with self.assertRaises(OperationError):
            begin(unknown, due - TICK, lookup=True)
        self.assertIs(begin(unknown, due, lookup=True).state, State.RECONCILING)

    def test_unusable_provider_delay_does_not_erase_history(self) -> None:
        invalid = finish(FIRST, header="invalid")
        self.assertIs(invalid.state, State.MANUAL_REVIEW)
        self.assertIs(invalid.attempts[-1].outcome, AttemptOutcome.VERIFIED_NO_EFFECT)
        self.assertIsNone(invalid.claim)
        too_late = schedule(finish(FIRST, header="300"))
        self.assertIs(too_late.state, State.MANUAL_REVIEW)
        self.assertIsNone(too_late.next_action_at)

    def test_prior_checks_cannot_be_reused(self) -> None:
        with self.assertRaises(OperationError):
            begin(PLAN, check=approval(KNOWN))
        with self.assertRaises(OperationError):
            SECOND.require_dispatch(active(SECOND), now=NOW, check=approval(PLAN), **REQUEST)
        with self.assertRaises(OperationError):
            SECOND.require_dispatch(active(SECOND), now=NOW, **REQUEST)
        with self.assertRaises(OperationError):
            SECOND.require_dispatch(active(FIRST), now=NOW, check=approval(SECOND), **REQUEST)

    def test_current_provider_may_veto_each_stage(self) -> None:
        for name in ("retry_permitted", "in_flight_safe"):
            changes = {name: False}
            with self.assertRaises(OperationError):
                KNOWN.schedule_retry(now=NOW, check=replace(approval(KNOWN), **changes))
            with self.assertRaises(OperationError):
                begin(PLAN, check=replace(approval(PLAN), **changes))
            revoked = replace(approval(SECOND), **changes)
            with self.assertRaises(OperationError):
                SECOND.require_dispatch(active(SECOND), now=NOW, check=revoked, **REQUEST)

    def test_expiry_in_each_phase(self) -> None:
        """REL-QA-013: newer assessments cannot extend an expired observation."""
        boundary = NOW + 300 * SEC
        with self.assertRaises(OperationError):
            schedule(KNOWN, boundary)
        with self.assertRaises(OperationError):
            begin(PLAN, boundary, approval(PLAN, boundary))
        with self.assertRaises(OperationError):
            SECOND.require_dispatch(
                active(SECOND), now=boundary, check=approval(SECOND, boundary), **REQUEST
            )
        with self.assertRaises(OperationError):
            PLAN.expire_retry(now=boundary - TICK)
        expired = PLAN.expire_retry(now=boundary)
        self.assertIs(expired.state, State.MANUAL_REVIEW)
        self.assertIsNone(expired.next_action_at)
        self.assertEqual(expired.events[-2].kind, EventKind.RETRY_EXPIRED)
        with self.assertRaises(OperationError):
            begin(expired, boundary)

    def test_original_and_shortened_approvals_remain_upper_bounds(self) -> None:
        check = replace(approval(KNOWN), valid_until=NOW + 2 * SEC)
        planned = KNOWN.schedule_retry(now=NOW, check=check, draw=lambda _: 0)
        with self.assertRaises(OperationError):
            begin(planned, NOW + 2 * SEC, approval(planned, NOW + 2 * SEC))
        running = begin(planned, check=replace(approval(planned), valid_until=NOW + SEC))
        with self.assertRaises(OperationError):
            running.require_dispatch(
                active(running), now=NOW + SEC, check=approval(running, NOW + SEC), **REQUEST
            )

    def test_exhaustion_with_verified_nonexecution(self) -> None:
        """DOM-QA-013: three total executions, including the original."""
        third = retry(finish(SECOND))
        done = finish(third)
        self.assertIs(done.state, State.FAILED)
        self.assertIs(done.effect, Effect.VERIFIED_NO_EFFECT)
        self.assertEqual(done.result.attempt_count, 3)
        self.assertIs(done.events[-1].kind, EventKind.RETRY_EXHAUSTED)
        self.assertEqual(done.result.completed_at, NOW)
        with self.assertRaises(OperationError):
            begin(done)
        single = finish(begin(registration(RetryPolicy(max_attempts=1))))
        self.assertIs(single.state, State.FAILED)

    def test_exhaustion_with_uncertain_effect(self) -> None:
        """DOM-QA-014: exhaustion and lease expiry never prove nonexecution."""
        last = retry(finish(SECOND))
        owner = active(last)
        for done in (last.finish(owner, now=NOW), last.expire(owner, now=owner.expires_at)):
            self.assertIs(done.state, State.MANUAL_REVIEW)
            self.assertIs(done.effect, Effect.UNRESOLVED)
            self.assertIsNone(done.result.completed_at)
            self.assertIsNone(done.claim)

    def test_configured_lookup_budget_is_operation_wide(self) -> None:
        limited = replace(PROTECTED, max_reconciliations=1)
        replay = retry(protected_candidate(limited))
        self.assertEqual(replay.result.reconciliation_count, 1)
        self.assertIs(finish(replay).state, State.MANUAL_REVIEW)
        first = begin(registration(limited))
        lookup = begin(first.finish(active(first), now=NOW), lookup=True)
        self.assertIs(finish(lookup, Observation.INCONCLUSIVE).state, State.MANUAL_REVIEW)

    def test_unresolved_replay_requires_explicit_policy_and_retention(self) -> None:
        with self.assertRaises(OperationError):
            schedule(protected_candidate(RetryPolicy()))
        op = protected_candidate()
        self.assertIs(op.effect, Effect.UNRESOLVED)
        with self.assertRaises(OperationError):
            op.schedule_retry(now=NOW, check=replace(approval(op), retained_until=None))
        planned = schedule(op)
        with self.assertRaises(OperationError):
            planned.cancel(now=NOW)
        with self.assertRaises(OperationError):
            begin(planned, check=replace(approval(planned), retained_until=NOW))

    def test_protected_replay_arrival_deadline(self) -> None:
        op = protected_candidate()
        check = replace(approval(op), retained_until=NOW + 2 * SEC)
        planned = op.schedule_retry(now=NOW, check=check, draw=lambda _: 0)
        running = begin(planned, check=approval(planned))
        for deadline in (None, NOW, NOW + 2 * SEC, NOW + 3 * SEC):
            with self.assertRaises(OperationError):
                running.require_dispatch(
                    active(running),
                    now=NOW,
                    check=approval(running),
                    arrival_deadline=deadline,
                    **REQUEST,
                )
        running.require_dispatch(
            active(running), now=NOW, check=approval(running), arrival_deadline=NOW + SEC, **REQUEST
        )
        reduced = replace(approval(running), retained_until=NOW + SEC)
        with self.assertRaises(OperationError):
            running.require_dispatch(
                active(running), now=NOW, check=reduced, arrival_deadline=NOW + SEC, **REQUEST
            )

    def test_protected_replay_cannot_clear_prior_uncertainty(self) -> None:
        """CLR-001: even a direct success cannot exclude an earlier duplicate."""
        for observation in (Observation.COMPLETION, Observation.NONEXECUTION):
            running = retry(protected_candidate())
            later = finish(running, observation)
            self.assertIs(later.state, State.UNKNOWN)
            self.assertIs(later.effect, Effect.UNRESOLVED)
            with self.assertRaises(OperationError):
                later.cancel(now=NOW)
            lookup = begin(later, lookup=True)
            self.assertIs(finish(lookup, Observation.COMPLETION).state, State.CONFIRMED)

    def test_protected_final_replay_cannot_be_failed_or_cancelled(self) -> None:
        limited = replace(PROTECTED, max_attempts=2)
        done = finish(retry(protected_candidate(limited)))
        self.assertIs(done.state, State.MANUAL_REVIEW)
        self.assertIs(done.effect, Effect.UNRESOLVED)
        with self.assertRaises(OperationError):
            done.cancel(now=NOW)


class DomainInvariantTests(TestCase):
    def test_active_lookup_must_release_its_claim_before_review(self) -> None:
        """DOM-QA-010/012: a direct escalation cannot orphan an active lease."""
        unknown = FIRST.finish(active(FIRST), now=NOW)
        lookup = begin(unknown, lookup=True)
        owner = active(lookup)
        for op in (FIRST, lookup):
            with self.assertRaises(OperationError):
                op.request_review(now=NOW)
            with self.assertRaises(OperationError):
                op.request_review(now=active(op).expires_at)
        review = lookup.finish(owner, now=NOW)
        self.assertIs(review.state, State.MANUAL_REVIEW)
        self.assertIsNone(review.claim)
        recovered = lookup.expire(owner, now=owner.expires_at)
        self.assertIs(recovered.state, State.UNKNOWN)
        self.assertIsNone(recovered.request_review(now=owner.expires_at).claim)

    def test_contradictory_receipts_block_cancellation_and_retry(self) -> None:
        """CLR-001: a completion receipt survives later lookups and evidence expiry."""
        seen = finish(retry(protected_candidate()), Observation.COMPLETION, lifetime=TICK)
        lookup = begin(seen, lookup=True)
        later = finish(lookup, Observation.INCONCLUSIVE)
        disputed = finish(begin(later, NOW + SEC, lookup=True), at=NOW + SEC)
        self.assertIs(disputed.state, State.MANUAL_REVIEW)
        self.assertIs(disputed.effect, Effect.UNRESOLVED)
        self.assertIs(disputed.reconciliations[-1].outcome, ReconciliationOutcome.CONFLICTING)
        self.assertEqual(disputed.evidence[:-1], later.evidence)
        self.assertIs(disputed.evidence[-1].observation, Observation.NONEXECUTION)
        self.assertIs(disputed.events[-1].kind, EventKind.REVIEW_REQUIRED)
        self.assertIsNone(disputed.claim)
        self.assertIsNone(disputed.result.completed_at)
        with self.assertRaises(OperationError):
            disputed.cancel(now=NOW + SEC)
        with self.assertRaises(OperationError):
            schedule(disputed, NOW + SEC)

    def test_retained_key_after_completion_cannot_authorize_another_write(self) -> None:
        seen = finish(retry(protected_candidate()), Observation.COMPLETION)
        lookup = begin(seen, lookup=True)
        result = finish(
            lookup, Observation.REPLAY_PROTECTION, source=EvidenceSource.IDEMPOTENCY_RECORD
        )
        self.assertIs(result.state, State.MANUAL_REVIEW)
        self.assertIs(result.effect, Effect.UNRESOLVED)
        self.assertIs(result.reconciliations[-1].outcome, ReconciliationOutcome.INCONCLUSIVE)
        self.assertIsNone(result.claim)
        with self.assertRaises(OperationError):
            schedule(result)

    def test_weak_positive_does_not_override_authoritative_nonexecution(self) -> None:
        weak = finish(FIRST, Observation.COMPLETION, source=EvidenceSource.INDIRECT_SEARCH)
        result = finish(begin(weak, lookup=True))
        self.assertIs(result.state, State.RETRYABLE)
        self.assertIs(result.effect, Effect.VERIFIED_NO_EFFECT)
        self.assertIs(schedule(result).state, State.RETRY_SCHEDULED)

    def test_inconsistent_retry_date_blocks_automatic_action(self) -> None:
        for day in ("Mon", "Thu", "Sat"):
            header = f"{day}, 25 Dec 2026 00:02:00 GMT"
            for outcome in (Observation.NONEXECUTION, Observation.INCONCLUSIVE):
                blocked = finish(FIRST, outcome, header=header)
                self.assertIs(blocked.state, State.MANUAL_REVIEW)
                self.assertIsNone(blocked.next_action_at)
                self.assertIsNone(blocked.claim)
        valid = finish(FIRST, header="Fri, 25 Dec 2026 00:02:00 GMT")
        self.assertEqual(schedule(valid).next_action_at, NOW + 120 * SEC)

    def test_previous_worker_cannot_dispatch_or_commit_after_renewal(self) -> None:
        """DOM-QA-011/023: fence and revision alone cannot identify a live lease."""
        replay = retry(protected_candidate())
        first = active(replay)
        later = replay.renew(first, now=NOW + SEC, expires_at=first.expires_at + SEC)
        current = active(later)
        self.assertEqual(current.fence, first.fence)
        self.assertEqual(later.revision, replay.revision)
        args = dict(now=NOW + SEC, check=approval(later, NOW + SEC), arrival_deadline=NOW + 2 * SEC)
        with self.assertRaises(OperationError):
            later.require_dispatch(first, **args, **REQUEST)
        with self.assertRaises(OperationError):
            later.finish(first, now=NOW + SEC)
        with self.assertRaises(OperationError):
            later.expire(first, now=first.expires_at)
        later.require_dispatch(current, **args, **REQUEST)
        lost = later.expire(current, now=current.expires_at)
        self.assertIs(lost.effect, Effect.UNRESOLVED)
        self.assertIsNone(lost.attempts[-1].outcome)
        with self.assertRaises(OperationError):
            begin(lost, current.expires_at)

    def test_lost_response_reconciles_without_a_second_execution(self) -> None:
        """DOM-QA-007: simulate one accepted write, a timeout and a matched lookup."""
        provider = []
        FIRST.require_dispatch(active(FIRST), now=NOW, **REQUEST)
        provider.append(FIRST.intent.identity)
        unknown = FIRST.finish(active(FIRST), now=NOW)
        with self.assertRaises(OperationError):
            begin(unknown)
        lookup = begin(unknown, lookup=True)
        self.assertEqual(provider, [lookup.intent.identity])
        confirmed = finish(lookup, Observation.COMPLETION, source=EvidenceSource.MATCHED_EFFECT)
        self.assertIs(confirmed.state, State.CONFIRMED)
        self.assertEqual(confirmed.result.attempt_count, 1)
        self.assertEqual(confirmed.result.reconciliation_count, 1)
        self.assertIsNone(confirmed.claim)
        with self.assertRaises(OperationError):
            begin(confirmed)
        with self.assertRaises(OperationError):
            confirmed.require_dispatch(active(FIRST), now=NOW, **REQUEST)

    def test_budget_extremes_preserve_history_and_terminal_state(self) -> None:
        """DOM-QA-013/014: exhaust every supported execution budget."""
        for limit in range(1, 21):
            current = begin(registration(RetryPolicy(max_attempts=limit)))
            for number in range(1, limit):
                previous = current
                current = retry(finish(previous))
                self.assertEqual(current.events[: len(previous.events)], previous.events)
                self.assertEqual(current.result.attempt_count, number + 1)
                self.assertEqual(active(current).fence, number + 1)
            failed = finish(current)
            review = current.finish(active(current), now=NOW)
            self.assertIs(failed.state, State.FAILED)
            self.assertIs(failed.effect, Effect.VERIFIED_NO_EFFECT)
            self.assertIs(review.state, State.MANUAL_REVIEW)
            self.assertIs(review.effect, Effect.UNRESOLVED)
            for result in (failed, review):
                self.assertEqual(result.result.attempt_count, limit)
                self.assertIsNone(result.claim)
                self.assertIsNone(result.next_action_at)
                with self.assertRaises(OperationError):
                    begin(result)
                with self.assertRaises(OperationError):
                    result.cancel(now=NOW)

    def test_reconciliation_matrix(self) -> None:
        """Check every source and observation after an ambiguous write and an optional lookup."""
        cases = 0
        for execution in (FIRST, SECOND, retry(protected_candidate())):
            for source, observation in product(EvidenceSource, Observation):
                prior = finish(execution, observation, source=source)
                self.assertIsNone(prior.claim)
                if prior.state is not State.UNKNOWN:
                    continue
                self.assertIs(prior.effect, Effect.UNRESOLVED)
                later = finish(begin(prior, lookup=True), Observation.INCONCLUSIVE)
                for candidate in (prior, later):
                    cases += self.check_lookup_matrix(begin(candidate, lookup=True))
        self.assertEqual(cases, 4896)

    def check_lookup_matrix(self, lookup: Operation) -> int:
        completed = any(a.outcome is AttemptOutcome.VERIFIED_COMPLETION for a in lookup.attempts)
        count = 0
        for source, observation in product(EvidenceSource, Observation):
            count += 1
            result = finish(lookup, observation, source=source)
            self.assertIsNone(result.claim)
            self.assertEqual(result.events[: len(lookup.events)], lookup.events)
            self.assertGreater(result.revision, lookup.revision)
            self.assertEqual(result.attempts, lookup.attempts)
            if completed:
                self.assertIn(result.state, (State.CONFIRMED, State.UNKNOWN, State.MANUAL_REVIEW))
                self.assertIsNot(result.effect, Effect.VERIFIED_NO_EFFECT)
            if result.effect is Effect.UNRESOLVED:
                with self.assertRaises(OperationError):
                    result.cancel(now=NOW)
            if result.state is State.CONFIRMED:
                self.assertIs(observation, Observation.COMPLETION)
                self.assertIn(source, (EvidenceSource.RECEIPT, EvidenceSource.MATCHED_EFFECT))
            if result.state is State.RETRYABLE:
                outcome = result.reconciliations[-1].outcome
                self.assertIs(outcome, ReconciliationOutcome.SAFE_TO_RETRY)
                if result.effect is Effect.UNRESOLVED and not result.policy.allow_protected_replay:
                    with self.assertRaises(OperationError):
                        schedule(result)
                else:
                    self.assertIs(schedule(result).state, State.RETRY_SCHEDULED)
            with self.assertRaises(OperationError):
                begin(result)
        return count

    def test_replacement_cannot_register_an_existing_snapshot_again(self) -> None:
        """INV-007/010: an explicit registration timestamp must not reset history."""
        unknown = FIRST.finish(active(FIRST), now=NOW)
        lookup = begin(unknown, lookup=True)
        snapshots = (
            registration(),
            FIRST,
            unknown,
            lookup,
            KNOWN,
            PLAN,
            unknown.request_review(now=NOW),
            finish(FIRST, Observation.COMPLETION),
            finish(lookup, Observation.COMPLETION),
            finish(begin(registration(RetryPolicy(max_attempts=1)))),
            registration().cancel(now=NOW),
        )
        self.assertEqual({op.state for op in snapshots}, set(State))
        for op in snapshots:
            before = op.result
            with self.assertRaises((TypeError, ValueError)):
                replace(op, registered_at=op.created_at)
            with self.assertRaises((TypeError, ValueError)):
                replace(op, registered_at=NOW + SEC, policy=PROTECTED)
            if hasattr(copy, "replace"):
                with self.assertRaises((TypeError, ValueError)):
                    copy.replace(op, registered_at=op.created_at)
            self.assertEqual(copy.copy(op), op)
            self.assertEqual(op.result, before)
