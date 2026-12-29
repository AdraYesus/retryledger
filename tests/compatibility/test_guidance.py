"""Check the complete state/effect matrix independently of the message table."""

from dataclasses import replace
from datetime import UTC, datetime
from unittest import TestCase
from unittest.mock import MagicMock
from uuid import UUID

from retryledger import Effect, OperationResult, State, explain

_RESULT = OperationResult(
    operation_id=UUID(int=1),
    correlation_id=UUID(int=2),
    state=State.UNKNOWN,
    effect=Effect.UNRESOLVED,
    revision=1,
    attempt_count=1,
    reconciliation_count=0,
    updated_at=datetime(2026, 1, 1, tzinfo=UTC),
    completed_at=None,
    next_action_at=None,
    reference=None,
)


class GuidanceTests(TestCase):
    def test_all_pairs(self):
        expected = {
            Effect.VERIFIED_NO_EFFECT: {
                State.PENDING: "may send",
                State.RETRYABLE: "eligibility",
                State.RETRY_SCHEDULED: "fresh dispatch",
                State.MANUAL_REVIEW: "manual review",
                State.FAILED: "failed",
                State.CANCELLED: "Cancellation",
            },
            Effect.UNRESOLVED: {
                State.EXECUTING: "uncertain",
                State.UNKNOWN: "empty lookup",
                State.RECONCILING: "lookup started",
                State.RETRYABLE: "protected retry",
                State.RETRY_SCHEDULED: "fresh protection",
                State.MANUAL_REVIEW: "may have succeeded",
            },
            Effect.VERIFIED_COMPLETION: {
                State.SUCCEEDED: "direct receipt",
                State.CONFIRMED: "Reconciliation",
            },
        }
        messages = set()
        rejected = 0
        for state in State:
            for effect in Effect:
                with self.subTest(state=state, effect=effect):
                    result = replace(_RESULT, state=state, effect=effect)
                    text = explain(result)
                    self.assertIs(type(text), str)
                    self.assertNotIn(str(result.operation_id), text)
                    self.assertNotIn("safe to retry", text.lower())
                    if state in expected[effect]:
                        self.assertIn(expected[effect][state], text)
                        messages.add(text)
                    else:
                        self.assertIn("Stop automation, reload", text)
                        rejected += 1
        self.assertEqual((len(messages), rejected), (14, 19))

    def test_invalid_values_never_invoke_callbacks(self):
        value = MagicMock()
        with self.assertRaises(TypeError):
            explain(value)
        for field in ("state", "effect"):
            self.assertIn("Stop automation", explain(replace(_RESULT, **{field: value})))
        self.assertEqual(explain(replace(_RESULT, reference=value)), explain(_RESULT))
        self.assertEqual(value.mock_calls, [])

    def test_old_snapshot_retains_uncertainty(self):
        recovered = replace(
            _RESULT, state=State.CONFIRMED, effect=Effect.VERIFIED_COMPLETION, revision=2
        )
        self.assertIn("completion", explain(recovered))
        self.assertIn("may have succeeded", explain(_RESULT))
