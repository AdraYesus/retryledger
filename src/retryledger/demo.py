"""Offline contact creation, lost acknowledgement and recovery after reopening SQLite."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from retryledger.config.settings import Settings
from retryledger.domain.errors import OperationError
from retryledger.domain.lifecycle import State
from retryledger.infrastructure.providers._transport import Bearer
from retryledger.infrastructure.providers.hubspot import HubSpotContacts
from retryledger.sdk import Client


def run_demo() -> dict[str, object]:
    """Use a private temporary ledger and an in-memory mock. Never use live credentials."""
    contacts: list[dict[str, object]] = []
    lookups = 0

    def server(request: httpx.Request) -> httpx.Response:
        nonlocal lookups
        data = json.loads(request.content)
        if request.url.path.endswith("/batch/read"):
            lookups += 1
            return httpx.Response(200, json={"status": "COMPLETE", "results": contacts})
        contacts.append({"id": "718", "archived": False, "properties": data["properties"]})
        raise httpx.ReadTimeout("Simulated lost response")

    def adapter() -> HubSpotContacts:
        return HubSpotContacts(
            namespace="demo",
            portal="1729",
            credentials=lambda: Bearer(
                origin="https://api.hubapi.com", account="1729", token="offline-only"
            ),
            unique_property_verified=True,
            mock=httpx.MockTransport(server),
        )

    with TemporaryDirectory() as folder:
        settings = Settings(path=Path(folder) / "demo.sqlite")
        payload = {"properties": {"email": "person@example.invalid"}}
        with adapter() as first, Client(settings, first, create=True) as writer:
            initial = writer.execute("signup-1", payload)
        with adapter() as second, Client(settings, second) as reader:
            result = reader.reconcile(initial.operation_id)
            repeated = reader.execute("signup-1", payload)
            events = reader.history(result.operation_id)
        if (
            initial.state is not State.UNKNOWN
            or result.state is not State.CONFIRMED
            or repeated != result
            or len(contacts) != 1
            or lookups != 1
        ):
            raise OperationError("Unexpected offline demonstration outcome")
        return {
            "initial": initial.state.name,
            "recovered": result.state.name,
            "writes": len(contacts),
            "lookups": lookups,
            "events": [event.kind.name for event in events],
        }
