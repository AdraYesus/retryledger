"""Offline, single-caller contact simulation. Use synthetic data only."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol

import httpx

from retryledger.config.settings import Settings
from retryledger.domain.errors import OperationError
from retryledger.infrastructure.storage._database import _require_wal_fix
from retryledger.ports.storage import StorageUnavailable
from retryledger.providers import Bearer, HubSpotContacts
from retryledger.sdk import Client

__all__ = ["LostContactResponse", "lost_contact_response"]

_ORIGIN = "https://api.hubapi.com"
_CREATE = _ORIGIN + "/crm/objects/2026-09/contacts"
_MARKER = "retryledger_operation_id"
_DIGEST = "retryledger_fingerprint"


class LostContactResponse(Protocol):
    """One temporary ledger and one simulated service across client restarts."""

    @property
    def client(self) -> Client:
        """The current SDK client, owned by this context."""
        ...

    @property
    def writes(self) -> int:
        """All accepted creates, including duplicates."""
        ...

    @property
    def lookups(self) -> int:
        """All reads received by the service."""
        ...

    def reopen(self) -> Client:
        """Close the current client and adapter, then open the existing ledger."""
        ...


class _Contacts:
    """Keep the marker and digest actually sent. Never deduplicate or infer a match."""

    def __init__(self) -> None:
        self.rows: list[dict[str, str]] = []
        self.lookups = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or str(request.url) not in (_CREATE, _CREATE + "/batch/read"):
            raise ValueError("Unexpected offline request")
        body = json.loads(request.content)
        if str(request.url) == _CREATE:
            props = body["properties"]
            self.rows.append({_MARKER: props[_MARKER], _DIGEST: props[_DIGEST]})
            if len(self.rows) == 1:
                raise httpx.ReadTimeout("Simulated lost acknowledgement")
            return httpx.Response(201, json=self._record(len(self.rows), self.rows[-1]))

        self.lookups += 1
        if body["idProperty"] != _MARKER or len(body["inputs"]) != 1:
            raise ValueError("Expected a single operation marker")
        marker = body["inputs"][0]["id"]
        matches = [
            self._record(index, row)
            for index, row in enumerate(self.rows, 1)
            if row[_MARKER] == marker
        ]
        return httpx.Response(200, json={"status": "COMPLETE", "results": matches})

    @staticmethod
    def _record(index: int, row: dict[str, str]) -> dict[str, object]:
        return {"id": str(index), "archived": False, "properties": row}


class _Scenario:
    def __init__(self, path: Path) -> None:
        self._settings = Settings(path=path)
        self._service = _Contacts()
        self._resources = ExitStack()
        self._client: Client | None = None
        self._open(create=True)

    def _open(self, *, create: bool) -> None:
        with ExitStack() as resources:
            provider = HubSpotContacts(
                namespace="demo",
                portal="1729",
                credentials=lambda: Bearer(origin=_ORIGIN, account="1729", token="offline-only"),
                unique_property_verified=True,
                mock=httpx.MockTransport(self._service),
            )
            resources.callback(provider.close)
            client = Client(self._settings, provider, create=create)
            resources.callback(client.close)
            self._resources = resources.pop_all()
            self._client = client

    def close(self) -> None:
        self._client = None
        self._resources.close()

    @property
    def client(self) -> Client:
        if self._client is None:
            raise OperationError("Contact simulation closed")
        return self._client

    @property
    def writes(self) -> int:
        return len(self._service.rows)

    @property
    def lookups(self) -> int:
        return self._service.lookups

    def reopen(self) -> Client:
        if self._client is None:
            raise OperationError("Contact simulation closed")
        self.close()
        guard = Path(str(self._settings.path) + ".rlguard")
        if guard.is_symlink() or not guard.is_file():
            raise StorageUnavailable("Missing or unsafe simulation guard")
        self._open(create=False)
        return self.client


@contextmanager
def lost_contact_response() -> Iterator[LostContactResponse]:
    """Save the first contact and lose its reply. No network or live configuration."""
    try:
        _require_wal_fix()
    except StorageUnavailable as error:
        version = ".".join(map(str, sqlite3.sqlite_version_info))
        raise StorageUnavailable(f"Detected SQLite {version}. {error}") from None
    with TemporaryDirectory() as folder:
        scenario = _Scenario(Path(folder) / "demo.sqlite")
        try:
            yield scenario
        finally:
            scenario.close()
