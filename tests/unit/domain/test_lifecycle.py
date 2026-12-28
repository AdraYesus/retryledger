"""Offline checks for the lifecycle graph and CLR-001."""

from itertools import product
from unittest import TestCase

from retryledger.domain.lifecycle import (
    AttemptOutcome,
    Effect,
    State,
    effect_after_attempt,
    exhausted_retry_target,
    has_edge,
    terminal_evidence_compatible,
)

# Independent reverse index of the approved transitions, grouped by destination.
PREDECESSORS = {
    "PENDING": "",
    "EXECUTING": "PENDING RETRY_SCHEDULED",
    "UNKNOWN": "EXECUTING RECONCILING",
    "RECONCILING": "UNKNOWN MANUAL_REVIEW",
    "RETRYABLE": "EXECUTING RECONCILING MANUAL_REVIEW",
    "RETRY_SCHEDULED": "RETRYABLE",
    "MANUAL_REVIEW": "UNKNOWN RECONCILING RETRYABLE RETRY_SCHEDULED",
    "SUCCEEDED": "EXECUTING",
    "CONFIRMED": "RECONCILING MANUAL_REVIEW",
    "FAILED": "EXECUTING RECONCILING RETRYABLE RETRY_SCHEDULED MANUAL_REVIEW",
    "CANCELLED": "PENDING RETRYABLE RETRY_SCHEDULED MANUAL_REVIEW",
}


class LifecycleTests(TestCase):
    def test_matrix(self) -> None:
        """DOM-QA-012, SEC-QA-014 and INV-010."""
        self.assertEqual({state.name for state in State}, set(PREDECESSORS))
        for source, target in product(State, repeat=2):
            with self.subTest(source=source, target=target):
                expected = source.name in PREDECESSORS[target.name].split()
                self.assertEqual(has_edge(source, target), expected)

    def test_terminal_evidence(self) -> None:
        """INV-009, DOM-QA-020 and CLR-001, including manual decisions."""
        required = {
            State.SUCCEEDED: Effect.VERIFIED_COMPLETION,
            State.CONFIRMED: Effect.VERIFIED_COMPLETION,
            State.FAILED: Effect.VERIFIED_NO_EFFECT,
            State.CANCELLED: Effect.VERIFIED_NO_EFFECT,
        }
        for source, target, effect in product(State, State, Effect):
            with self.subTest(source=source, target=target, effect=effect):
                edge = source.name in PREDECESSORS[target.name].split()
                expected = edge and required.get(target) is effect
                self.assertEqual(terminal_evidence_compatible(source, target, effect), expected)

    def test_exhaustion(self) -> None:
        """DOM-QA-013/014 and INV-015."""
        for state in (State.RETRYABLE, State.RETRY_SCHEDULED):
            self.assertIs(exhausted_retry_target(state, Effect.UNRESOLVED), State.MANUAL_REVIEW)
            self.assertIs(exhausted_retry_target(state, Effect.VERIFIED_NO_EFFECT), State.FAILED)
            self.assertIs(
                exhausted_retry_target(state, Effect.VERIFIED_COMPLETION), State.MANUAL_REVIEW
            )

    def test_exhaustion_cannot_reopen_or_skip_states(self) -> None:
        for state in set(State) - {State.RETRYABLE, State.RETRY_SCHEDULED}:
            with self.assertRaises(ValueError):
                exhausted_retry_target(state, Effect.UNRESOLVED)

    def test_attempt_classification_with_no_prior_effect(self) -> None:
        cases = (
            (AttemptOutcome.AMBIGUOUS, Effect.UNRESOLVED),
            (AttemptOutcome.VERIFIED_NO_EFFECT, Effect.VERIFIED_NO_EFFECT),
            (AttemptOutcome.VERIFIED_COMPLETION, Effect.VERIFIED_COMPLETION),
        )
        for outcome, expected in cases:
            self.assertIs(effect_after_attempt(Effect.VERIFIED_NO_EFFECT, outcome), expected)

    def test_replay_cannot_erase_an_earlier_timeout(self) -> None:
        """CLR-001: even a successful single attempt cannot prove uniqueness."""
        prior = effect_after_attempt(Effect.VERIFIED_NO_EFFECT, AttemptOutcome.AMBIGUOUS)
        for replay in AttemptOutcome:
            result = effect_after_attempt(prior, replay)
            self.assertIs(result, Effect.UNRESOLVED)
            self.assertFalse(terminal_evidence_compatible(State.EXECUTING, State.FAILED, result))
            self.assertFalse(
                terminal_evidence_compatible(State.RETRY_SCHEDULED, State.CANCELLED, result)
            )
            self.assertIs(exhausted_retry_target(State.RETRYABLE, result), State.MANUAL_REVIEW)

    def test_completed_operation_rejects_another_attempt(self) -> None:
        for outcome in AttemptOutcome:
            with self.assertRaises(ValueError):
                effect_after_attempt(Effect.VERIFIED_COMPLETION, outcome)

    def test_wrong_evidence_scope_is_rejected(self) -> None:
        with self.assertRaises(TypeError):
            effect_after_attempt(Effect.UNRESOLVED, Effect.UNRESOLVED)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            exhausted_retry_target(State.RETRYABLE, None)  # type: ignore[arg-type]
        self.assertFalse(has_edge(State.PENDING, "EXECUTING"))  # type: ignore[arg-type]
