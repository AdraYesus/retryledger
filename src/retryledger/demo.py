"""Offline contact creation, lost acknowledgement and recovery after reopening SQLite."""

from retryledger.domain.errors import OperationError
from retryledger.domain.lifecycle import State
from retryledger.testing import lost_contact_response


def run_demo() -> dict[str, object]:
    """Use a private temporary ledger and an in-memory mock. Never use live credentials."""
    with lost_contact_response() as demo:
        payload = {"properties": {"email": "person@example.invalid"}}
        initial = demo.client.execute("signup-1", payload)
        reader = demo.reopen()
        result = reader.reconcile(initial.operation_id)
        repeated = reader.execute("signup-1", payload)
        events = reader.history(result.operation_id)
        if (
            initial.state is not State.UNKNOWN
            or result.state is not State.CONFIRMED
            or repeated != result
            or demo.writes != 1
            or demo.lookups != 1
        ):
            raise OperationError("Unexpected offline demonstration outcome")
        return {
            "initial": initial.state.name,
            "recovered": result.state.name,
            "writes": demo.writes,
            "lookups": demo.lookups,
            "events": [event.kind.name for event in events],
        }
