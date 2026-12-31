"""Recover a simulated contact that is temporarily invisible to lookup."""

import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict

import httpx

from retryledger import Client, Effect, OperationResult, Settings, State
from retryledger.errors import OperationError
from retryledger.providers import Bearer, HubSpotContacts

_ORIGIN = "https://api.hubapi.com"
_CONTACTS = _ORIGIN + "/crm/objects/2026-09/contacts"
_PORTAL = "123"
_KEY = "offline-signup-1"
_EMAIL = "delayed@example.invalid"
_MARKER = "retryledger_operation_id"
_FINGERPRINT = "retryledger_fingerprint"
_FLOOR = timedelta(seconds=10)
_EVENTS = (
    "REGISTERED",
    "CLAIM_ACQUIRED",
    "EXECUTION_STARTED",
    "EXECUTION_UNKNOWN",
    "CLAIM_ACQUIRED",
    "RECONCILIATION_STARTED",
    "RECONCILIATION_COMPLETED",
    "CLAIM_ACQUIRED",
    "RECONCILIATION_STARTED",
    "RECONCILIATION_COMPLETED",
)


class Status(TypedDict):
    operation_id: str
    state: str
    effect: str
    revision: int
    next_action_at: str | None


def status(result: OperationResult) -> Status:
    """Expose only scoped status, not the key, evidence, payload or reference."""
    return {
        "operation_id": str(result.operation_id),
        "state": result.state.name,
        "effect": result.effect.name,
        "revision": result.revision,
        "next_action_at": result.next_action_at.isoformat() if result.next_action_at else None,
    }


def _require(condition: bool) -> None:
    if not condition:
        raise OperationError("Unexpected offline simulation result; stop for review")


class _SimulatedContacts:
    """Remote-like state survives client restarts, but never leaves this process."""

    def __init__(self) -> None:
        self.properties: dict[str, str] | None = None
        self.requests = 0
        self.writes = 0
        self.lookups = 0

    def require_counts(self, writes: int, lookups: int) -> None:
        # Count all attempted requests, even those that the mock rejects.
        _require((self.writes, self.lookups, self.requests) == (writes, lookups, writes + lookups))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        _require(request.method == "POST")
        url = str(request.url)
        body = json.loads(request.content)
        if url == _CONTACTS:
            _require(self.requests == 1 and self.properties is None)
            _require(type(body) is dict and set(body) == {"properties"})
            props = body["properties"]
            _require(
                type(props) is dict
                and set(props) == {"email", _MARKER, _FINGERPRINT}
                and props["email"] == _EMAIL
                and type(props[_MARKER]) is str
                and re.fullmatch(r"[0-9a-f]{32}", props[_MARKER]) is not None
                and type(props[_FINGERPRINT]) is str
                and re.fullmatch(r"[0-9a-f]{64}", props[_FINGERPRINT]) is not None
            )
            self.properties = dict(props)
            self.writes += 1
            # The remote commit already happened. The caller never receives its receipt.
            raise httpx.ReadTimeout("Simulated lost response", request=request)

        props = self.properties
        if (
            url != _CONTACTS + "/batch/read"
            or props is None
            or self.writes != 1
            or self.lookups >= 2
            or self.requests != self.lookups + 2
            or body
            != {
                "idProperty": _MARKER,
                "properties": [_MARKER, _FINGERPRINT],
                "inputs": [{"id": props[_MARKER]}],
            }
        ):
            raise OperationError("Unexpected offline request; stop for review")
        self.lookups += 1
        if self.lookups == 1:
            # A successful but empty search is not evidence that creation failed.
            # This mock supplies a synthetic provider floor larger than the initial jitter.
            return httpx.Response(
                200,
                headers={"Retry-After": "10"},
                json={"status": "COMPLETE", "results": []},
            )
        return httpx.Response(
            200,
            json={
                "status": "COMPLETE",
                "results": [{"id": "456", "archived": False, "properties": dict(props)}],
            },
        )

    def provider(self, clock: Callable[[], datetime]) -> HubSpotContacts:
        # Fresh adapters use the same synthetic account and the same mock service.
        return HubSpotContacts(
            namespace="offline-delayed-visibility",
            portal=_PORTAL,
            credentials=lambda: Bearer(origin=_ORIGIN, account=_PORTAL, token="offline-only"),
            unique_property_verified=True,  # Synthetic fixture, not live portal verification.
            clock=clock,
            mock=httpx.MockTransport(self.handle),
        )


def _reload(client: Client, expected: OperationResult) -> OperationResult:
    """Recover the original operation through its host-owned key, never execute again."""
    current = client.find(_KEY)
    if current != expected:
        raise OperationError("Original operation unavailable or changed; stop for review")
    loaded = client.get(expected.operation_id)
    _require(loaded == expected)
    return loaded


def _unknown(result: OperationResult) -> None:
    _require(
        result.state is State.UNKNOWN
        and result.effect is Effect.UNRESOLVED
        and result.reference is None
        and result.attempt_count == 1
    )


def example() -> dict[str, object]:
    """Run one fixed offline scenario; no sleeps, external actions or retries."""
    service = _SimulatedContacts()
    now = datetime(2026, 1, 1, tzinfo=UTC)

    def clock() -> datetime:
        return now

    with TemporaryDirectory() as folder:
        settings = Settings(path=Path(folder) / "contacts.sqlite")
        with (
            service.provider(clock) as provider,
            Client(settings, provider, create=True, clock=clock) as client,
        ):
            initial = client.execute(_KEY, {"properties": {"email": _EMAIL}})
            _unknown(initial)
            _require(initial.reconciliation_count == 0 and initial.next_action_at is None)
            _require(
                service.properties is not None
                and service.properties[_MARKER] == initial.operation_id.hex
            )
            service.require_counts(1, 0)

        with service.provider(clock) as provider, Client(settings, provider, clock=clock) as client:
            reopened = _reload(client, initial)
            service.require_counts(1, 0)
            # Trusted host explicitly requests a lookup of the persisted original operation.
            first_lookup = client.reconcile(reopened.operation_id)
            _unknown(first_lookup)
            _require(
                first_lookup.operation_id == initial.operation_id
                and first_lookup.revision > initial.revision
                and first_lookup.reconciliation_count == 1
            )
            due = first_lookup.next_action_at
            if due is None or due != now + _FLOOR:
                raise OperationError("Unexpected persisted lookup deadline; stop for review")
            service.require_counts(1, 1)
            after_first_history = client.history(initial.operation_id)

        with service.provider(clock) as provider, Client(settings, provider, clock=clock) as client:
            after_reopen = _reload(client, first_lookup)
            _require(client.history(initial.operation_id) == after_first_history)
            service.require_counts(1, 1)

            # The new adapter has no previous local cooldown. The ledger must enforce the floor.
            before_due = client.reconcile(after_reopen.operation_id)
            _require(before_due == after_reopen)
            _require(client.history(initial.operation_id) == after_first_history)
            service.require_counts(1, 1)

            # Advance the shared simulated UTC clock only to the stored due time.
            now = due
            recovered = client.reconcile(after_reopen.operation_id)
            _require(
                recovered.operation_id == initial.operation_id
                and recovered.revision > before_due.revision
                and recovered.state is State.CONFIRMED
                and recovered.effect is Effect.VERIFIED_COMPLETION
                and recovered.attempt_count == 1
                and recovered.reconciliation_count == 2
                and recovered.next_action_at is None
                and recovered.reference is not None
            )
            service.require_counts(1, 2)
            final_history = client.history(initial.operation_id)
            _require(tuple(event.kind.name for event in final_history) == _EVENTS)

        # Only durable reads after confirmation; no duplicate submission demonstration here.
        with service.provider(clock) as provider, Client(settings, provider, clock=clock) as client:
            final_reload = _reload(client, recovered)
            _require(client.history(initial.operation_id) == final_history)
            service.require_counts(1, 2)

        return {
            "initial": status(initial),
            "first_lookup": status(first_lookup),
            "after_reopen": status(after_reopen),
            "before_due": status(before_due),
            "recovered": status(recovered),
            "final_reload": status(final_reload),
            "test_counters": {
                "writes": service.writes,
                "lookups": service.lookups,
                "requests": service.requests,
            },
        }


def main() -> int:
    try:
        output = json.dumps(example(), indent=2)
    except Exception:
        # Unexpected outcomes stop automation; do not print raw errors or try another write.
        print('{"error":"offline_delayed_visibility_failed"}', file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
