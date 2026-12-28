"""Pure lifecycle constraints from OSS-SAF-003. No I/O or dispatch authorization."""

from enum import Enum, auto
from types import MappingProxyType
from typing import Final


class State(Enum):
    """Lifecycle position, independent of evidence about external effects."""

    PENDING = auto()
    EXECUTING = auto()
    UNKNOWN = auto()
    RECONCILING = auto()
    RETRYABLE = auto()
    RETRY_SCHEDULED = auto()
    MANUAL_REVIEW = auto()
    SUCCEEDED = auto()
    CONFIRMED = auto()
    FAILED = auto()
    CANCELLED = auto()


class Effect(Enum):
    """What is known across all attempts, including earlier uncertain writes."""

    UNRESOLVED = auto()
    VERIFIED_NO_EFFECT = auto()
    VERIFIED_COMPLETION = auto()


class AttemptOutcome(Enum):
    """Evidence scoped to one attempt, never to the entire operation."""

    AMBIGUOUS = auto()
    VERIFIED_NO_EFFECT = auto()
    VERIFIED_COMPLETION = auto()


def effect_after_attempt(prior: Effect, latest: AttemptOutcome) -> Effect:
    """Combine the pre-dispatch effect with one attempt's classified outcome.

    A successful replay cannot rule out a second effect from an earlier attempt.
    Only operation-wide reconciliation can settle that uncertainty. A completed
    operation is ineligible for another attempt.
    """
    if not isinstance(prior, Effect) or not isinstance(latest, AttemptOutcome):
        raise TypeError("Expected operation effect and attempt outcome")
    if prior is Effect.VERIFIED_COMPLETION:
        raise ValueError("Cannot append an attempt to a completed operation")
    if prior is Effect.UNRESOLVED or latest is AttemptOutcome.AMBIGUOUS:
        return Effect.UNRESOLVED
    if latest is AttemptOutcome.VERIFIED_NO_EFFECT:
        return Effect.VERIFIED_NO_EFFECT
    if latest is AttemptOutcome.VERIFIED_COMPLETION:
        return Effect.VERIFIED_COMPLETION
    raise ValueError("Unsupported attempt outcome")


_EDGES: Final[MappingProxyType[State, tuple[State, ...]]] = MappingProxyType(
    {
        State.PENDING: (State.EXECUTING, State.CANCELLED),
        State.EXECUTING: (State.SUCCEEDED, State.UNKNOWN, State.RETRYABLE, State.FAILED),
        State.UNKNOWN: (State.RECONCILING, State.MANUAL_REVIEW),
        State.RECONCILING: (
            State.CONFIRMED,
            State.RETRYABLE,
            State.UNKNOWN,
            State.MANUAL_REVIEW,
            State.FAILED,
        ),
        State.RETRYABLE: (
            State.RETRY_SCHEDULED,
            State.FAILED,
            State.CANCELLED,
            State.MANUAL_REVIEW,
        ),
        State.RETRY_SCHEDULED: (
            State.EXECUTING,
            State.CANCELLED,
            State.MANUAL_REVIEW,
            State.FAILED,
        ),
        State.MANUAL_REVIEW: (
            State.RECONCILING,
            State.CONFIRMED,
            State.RETRYABLE,
            State.FAILED,
            State.CANCELLED,
        ),
    }
)


def has_edge(current: State, target: State) -> bool:
    """Check graph membership only. An edge never grants permission to execute."""
    if not isinstance(current, State) or not isinstance(target, State):
        return False
    return target in _EDGES.get(current, ())


def terminal_evidence_compatible(current: State, target: State, effect: Effect) -> bool:
    """Reject unsupported terminal outcomes before provenance and claim checks.

    The caller must supply the verified operation-wide effect. A failed attempt
    alone cannot resolve a prior ambiguous write. Never infer proof from expiry.
    """
    if not has_edge(current, target):
        return False
    if target in (State.FAILED, State.CANCELLED):
        return effect is Effect.VERIFIED_NO_EFFECT
    if target in (State.SUCCEEDED, State.CONFIRMED):
        return effect is Effect.VERIFIED_COMPLETION
    return False


def exhausted_retry_target(current: State, effect: Effect) -> State:
    """Choose a destination after the execution budget runs out in a retry state."""
    if not isinstance(current, State) or not isinstance(effect, Effect):
        raise TypeError("Expected retry state and operation effect")
    if current not in (State.RETRYABLE, State.RETRY_SCHEDULED):
        raise ValueError("Expected a retry state")
    if effect is Effect.VERIFIED_NO_EFFECT:
        return State.FAILED
    return State.MANUAL_REVIEW
