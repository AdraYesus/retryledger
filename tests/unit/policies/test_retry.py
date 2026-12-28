"""Deterministic bounds, provider timing and approval checks. No sleeps or network."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from uuid import UUID

from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import EvidenceBinding
from retryledger.domain.identity import OperationKey, identify
from retryledger.domain.retry import RetryCheck, RetryPolicy, RetrySchedule, retry_after_at

NOW = datetime(2026, 12, 25, tzinfo=UTC)
SECOND = timedelta(seconds=1)
TICK = timedelta(microseconds=1)
KEY = OperationKey("ns", "crm", "store-a", "create-1")
IDENTITY = identify(KEY, operation_type="create", target="orders", payload={}, parameters={})
SCOPE = EvidenceBinding(
    operation_id=UUID(int=2), identity=IDENTITY, revision=3, attempt_id=UUID(int=1)
)
CHECK = RetryCheck(
    binding=SCOPE,
    checked_at=NOW,
    valid_until=NOW + 10 * SECOND,
    retry_permitted=True,
    in_flight_safe=True,
    retained_until=NOW + 5 * SECOND,
)


def maximum(stop: int) -> int:
    return stop - 1


class TimingTests(TestCase):
    def test_defaults_and_budgets(self) -> None:
        policy = RetryPolicy()
        self.assertEqual((policy.max_attempts, policy.max_reconciliations), (3, 5))
        self.assertFalse(policy.allow_protected_replay)
        with self.assertRaises(FrozenInstanceError):
            policy.max_attempts = 9
        for value in (True, 0, -1, 3, 4, 2.0):
            with self.assertRaises(OperationError):
                policy.due_at(attempts=value, now=NOW)

    def test_invalid_settings(self) -> None:
        for name, value in (
            ("max_attempts", 0),
            ("max_attempts", False),
            ("max_reconciliations", 21),
            ("max_reconciliations", 1.0),
            ("initial_delay", 1),
            ("initial_delay", SECOND * 61),
            ("initial_delay", SECOND * 0),
            ("cap", TICK),
            ("cap", None),
            ("multiplier", True),
            ("multiplier", 0),
            ("allow_protected_replay", 1),
        ):
            with self.assertRaises(ValidationError):
                replace(RetryPolicy(), **{name: value})

    def test_full_jitter_upper_and_lower_bounds(self) -> None:
        """REL-QA-011: verify every exponential window up to the maximum budget."""
        policy = RetryPolicy(max_attempts=20)
        for number in range(1, 20):
            limit = NOW + min(2 ** (number - 1), 60) * SECOND
            self.assertEqual(policy.due_at(attempts=number, now=NOW, draw=maximum), limit)
            self.assertEqual(policy.due_at(attempts=number, now=NOW, draw=lambda _: 0), NOW)
            self.assertTrue(NOW <= policy.due_at(attempts=number, now=NOW) <= limit)

    def test_custom_backoff_and_provider_minimum(self) -> None:
        policy = RetryPolicy(initial_delay=2 * TICK, multiplier=3, cap=8 * TICK, max_attempts=4)
        for number, delay in enumerate((2, 6, 8), start=1):
            due = policy.due_at(attempts=number, now=NOW, draw=maximum, not_before=NOW + TICK)
            self.assertEqual(due, NOW + delay * TICK)
        floor = NOW + 300 * SECOND
        self.assertEqual(policy.due_at(attempts=1, now=NOW, not_before=floor), floor)

    def test_invalid_jitter_and_clock_overflow(self) -> None:
        policy = RetryPolicy()
        for value in (True, -1, 1_000_001, 0.5):
            with self.assertRaises(ValidationError):
                policy.due_at(attempts=1, now=NOW, draw=lambda _, n=value: n)
        with self.assertRaises(ValidationError):
            policy.due_at(attempts=1, now=datetime.max.replace(tzinfo=UTC), draw=maximum)
        with self.assertRaises(ValidationError):
            policy.due_at(attempts=1, now=NOW, not_before=NOW.replace(tzinfo=None))

    def test_retry_after_formats(self) -> None:
        """REL-QA-012: a valid provider floor survives longer than the local cap."""
        for value in ("  120\t", "Fri, 25 Dec 2026 00:02:00 GMT"):
            self.assertEqual(retry_after_at(value, received_at=NOW), NOW + 120 * SECOND)
        for value in ("0", "Thu, 24 Dec 2026 23:59:59 GMT"):
            self.assertEqual(retry_after_at(value, received_at=NOW), NOW)
        self.assertEqual(retry_after_at("01", received_at=NOW + TICK), NOW + SECOND + TICK)

    def test_invalid_retry_after(self) -> None:
        for value in (
            "9" * 129,
            "9" * 40,
            "500000000000",
            "Fri, 35 Dec 2026 00:00:00 GMT",
            "invalid",
            "1\n",
            "1.5",
            "-1",
            "",
            3,
        ):
            with self.assertRaises(ValidationError):
                retry_after_at(value, received_at=NOW)

    def test_schedule_boundaries(self) -> None:
        plan = RetrySchedule(due_at=NOW, expires_at=NOW + SECOND)
        for at in (NOW, NOW + SECOND - TICK):
            plan.require_due(now=at)
        for at in (NOW - TICK, NOW + SECOND):
            with self.assertRaises(OperationError):
                plan.require_due(now=at)
        with self.assertRaises(OperationError):
            replace(plan, due_at=plan.expires_at)


class AssessmentTests(TestCase):
    def test_binding_and_timestamp_validation(self) -> None:
        for name, value in (
            ("binding", None),
            ("binding", replace(SCOPE, attempt_id=None)),
            ("checked_at", NOW.replace(tzinfo=None)),
            ("valid_until", NOW),
            ("retained_until", NOW.replace(tzinfo=None)),
            ("retry_permitted", 1),
            ("in_flight_safe", None),
        ):
            with self.assertRaises(ValidationError):
                replace(CHECK, **{name: value})

    def test_replay_checks_all_bounds(self) -> None:
        for check in (
            replace(CHECK, binding=replace(SCOPE, revision=0)),
            replace(CHECK, checked_at=NOW - TICK),
            replace(CHECK, checked_at=NOW + TICK),
            replace(CHECK, valid_until=NOW + TICK, checked_at=NOW - TICK),
            replace(CHECK, in_flight_safe=False),
            replace(CHECK, retry_permitted=False),
            replace(CHECK, retained_until=None),
            replace(CHECK, retained_until=NOW),
        ):
            with self.assertRaises(OperationError):
                check.deadline(expected=SCOPE, since=NOW, now=NOW, protected=True)
        for at in (CHECK.valid_until, CHECK.retained_until):
            with self.assertRaises(OperationError):
                CHECK.deadline(expected=SCOPE, since=NOW, now=at, protected=True)

    def test_retention_deadline_and_evidence_are_distinct(self) -> None:
        for protected, expected in ((False, CHECK.valid_until), (True, CHECK.retained_until)):
            actual = CHECK.deadline(expected=SCOPE, since=NOW, now=NOW, protected=protected)
            self.assertEqual(actual, expected)
