"""Show a host-owned, read-only status boundary with two offline simulations."""

import json
import sys
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, TypedDict

import httpx

from retryledger import Client, Effect, OperationResult, Settings, State, testing
from retryledger.errors import OperationConflict, OperationError, RetryLedgerError
from retryledger.providers import Bearer, GenericHTTP


class Status(TypedDict):
    operation_id: str
    state: str
    effect: str
    revision: int
    next_action_at: str | None


class Unavailable(TypedDict):
    error: Literal["operation_unavailable"]


def status(result: OperationResult) -> Status:
    """Project a trusted snapshot; never accept a consumer's JSON as authority."""
    return {
        "operation_id": str(result.operation_id),
        "state": result.state.name,
        "effect": result.effect.name,
        "revision": result.revision,
        "next_action_at": result.next_action_at.isoformat() if result.next_action_at else None,
    }


def status_reader(client: Client, key: str) -> Callable[[], Status | Unavailable]:
    """Bind one previously authorized action on the host, not in the consumer."""

    def read() -> Status | Unavailable:
        with suppress(RetryLedgerError):
            found = client.find(key)
            if found is not None:
                return status(client.get(found.operation_id))
        return {"error": "operation_unavailable"}

    return read


def _expect(result: OperationResult, state: State, effect: Effect) -> None:
    if (result.state, result.effect) != (state, effect):
        raise OperationError("Unexpected offline outcome; stop for review")


def _reconcile_unknown(client: Client, key: str, initial: OperationResult) -> OperationResult:
    # Trusted host decision, independent of any earlier JSON or consumer input.
    current = client.find(key)
    if current is None or current.operation_id != initial.operation_id:
        raise OperationError("Original operation unavailable; stop for review")
    _expect(current, State.UNKNOWN, Effect.UNRESOLVED)
    return client.reconcile(current.operation_id)  # The engine checks due time and evidence.


def lost_contact() -> dict[str, object]:
    # Fixed synthetic business intent selected by the single-caller host.
    key = "signup-1"
    contact = {"properties": {"email": "ada@example.invalid"}}
    with testing.lost_contact_response() as demo:
        first = demo.client.execute(key, contact)
        _expect(first, State.UNKNOWN, Effect.UNRESOLVED)
        before = status_reader(demo.client, key)()
        if before != status(first) or (demo.writes, demo.lookups) != (1, 0):
            raise OperationError("Unexpected initial simulation result")

        client = demo.reopen()
        read = status_reader(client, key)
        reopened = read()
        if reopened != before or (demo.writes, demo.lookups) != (1, 0):
            raise OperationError("Unexpected restart result")

        # The host explicitly authorizes one lookup, not another write.
        recovered = _reconcile_unknown(client, key, first)
        _expect(recovered, State.CONFIRMED, Effect.VERIFIED_COMPLETION)
        refreshed = read()
        if (
            refreshed != status(recovered)
            or recovered.operation_id != first.operation_id
            or recovered.revision <= first.revision
            or (demo.writes, demo.lookups) != (1, 1)
        ):
            raise OperationError("Unexpected reconciliation result")

        # Host-only controlled duplicate test AFTER verified completion.
        if client.execute(key, contact) != recovered:
            raise OperationError("Confirmed intent was not preserved")
        try:
            client.execute(key, {"properties": {"email": "other@example.invalid"}})
        except OperationConflict:
            pass
        else:
            raise OperationError("Changed intent was not rejected")
        if read() != refreshed or (demo.writes, demo.lookups) != (1, 1):
            raise OperationError("Unexpected duplicate handling result")

        return {
            "initial": before,
            "after_reopen": reopened,
            "refreshed": refreshed,
            "test_counters": {"writes": demo.writes, "lookups": demo.lookups},
        }


def uncorrelated_receipt() -> dict[str, object]:
    requests = 0
    origin = "https://orders.example.invalid"
    url = origin + "/orders"

    def service(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        if request.method != "POST" or str(request.url) != url or requests != 1:
            raise OperationError("Unexpected offline request")
        return httpx.Response(201, json={"status": "completed"})

    with (
        TemporaryDirectory() as folder,
        GenericHTTP(
            namespace="store",
            account="demo",
            url=url,
            credentials=lambda: Bearer(origin=origin, account="demo", token="offline-only"),
            mock=httpx.MockTransport(service),
        ) as provider,
        Client(Settings(path=Path(folder) / "orders.db"), provider, create=True) as client,
    ):
        key = "order-42"
        first = client.execute(key, {"quantity": 2})
        _expect(first, State.UNKNOWN, Effect.UNRESOLVED)
        read = status_reader(client, key)
        before = read()
        if before != status(first) or requests != 1:
            raise OperationError("Unexpected initial receipt result")

        # No authoritative lookup for this route. No fallback submission.
        reviewed = _reconcile_unknown(client, key, first)
        _expect(reviewed, State.MANUAL_REVIEW, Effect.UNRESOLVED)
        refreshed = read()
        if (
            refreshed != status(reviewed)
            or reviewed.operation_id != first.operation_id
            or reviewed.revision <= first.revision
            or requests != 1
        ):
            raise OperationError("Unexpected manual review result")

        return {
            "initial": before,
            "refreshed": refreshed,
            "test_counters": {"requests": requests},
        }


def example() -> dict[str, object]:
    """Return synthetic snapshots and separate test-only request counters."""
    return {"lost_contact": lost_contact(), "uncorrelated_receipt": uncorrelated_receipt()}


def main() -> int:
    try:
        output = json.dumps(example(), indent=2)
    except Exception:
        # Stop even on an unexpected failure. Never emit the raw error or replay.
        print('{"error":"offline_workflow_failed"}', file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
