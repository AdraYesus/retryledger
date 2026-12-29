"""Human-readable snapshot guidance with no recovery or dispatch authority."""

from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.operation import OperationResult

_REVIEW = "Unrecognized evidence. Stop automation, reload the operation and review its history."
_MESSAGES = {
    (State.PENDING, Effect.VERIFIED_NO_EFFECT): (
        "Registered with no attempt recorded. Check the original intent. Repeating it may send it."
    ),
    (State.EXECUTING, Effect.UNRESOLVED): (
        "An attempt was recorded. Delivery is uncertain. Inspect the claim before recovery."
    ),
    (State.UNKNOWN, Effect.UNRESOLVED): (
        "The write may have succeeded. Reconcile when due. An empty lookup cannot justify a resend."
    ),
    (State.RECONCILING, Effect.UNRESOLVED): (
        "A lookup started. Reload or recover the claim. Do not send another write."
    ),
    (State.RETRYABLE, Effect.UNRESOLVED): (
        "An earlier write may have succeeded. Only the engine can evaluate a protected retry."
    ),
    (State.RETRYABLE, Effect.VERIFIED_NO_EFFECT): (
        "Earlier attempts had no effect. The engine must still check retry eligibility."
    ),
    (State.RETRY_SCHEDULED, Effect.UNRESOLVED): (
        "An earlier write may have succeeded. The scheduled retry requires fresh protection checks."
    ),
    (State.RETRY_SCHEDULED, Effect.VERIFIED_NO_EFFECT): (
        "Earlier attempts had no effect. The scheduled retry still requires fresh dispatch checks."
    ),
    (State.MANUAL_REVIEW, Effect.UNRESOLVED): (
        "Stop automation. A write may have succeeded. Preserve the evidence for manual review."
    ),
    (State.MANUAL_REVIEW, Effect.VERIFIED_NO_EFFECT): (
        "Stop automation. No effect occurred, but the plan requires manual review."
    ),
    (State.SUCCEEDED, Effect.VERIFIED_COMPLETION): (
        "A direct receipt established completion. Use the recorded result."
    ),
    (State.CONFIRMED, Effect.VERIFIED_COMPLETION): (
        "Reconciliation established completion. Use the recorded result."
    ),
    (State.FAILED, Effect.VERIFIED_NO_EFFECT): (
        "The operation failed with no effect. Keep it closed."
    ),
    (State.CANCELLED, Effect.VERIFIED_NO_EFFECT): (
        "Cancellation was recorded. Retain the history and keep the operation closed."
    ),
}


def explain(result: OperationResult) -> str:
    """Describe evidence in a snapshot. This text never authorizes a write."""
    if type(result) is not OperationResult:
        raise TypeError("Expected an OperationResult")
    if type(result.state) is not State or type(result.effect) is not Effect:
        return _REVIEW
    return _MESSAGES.get((result.state, result.effect), _REVIEW)
