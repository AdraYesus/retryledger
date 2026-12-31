"""Deterministic offline checks of the delayed-visibility companion example."""

import json
import runpy
import socket
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import httpx

from retryledger import Client, Effect, State
from retryledger.errors import OperationError, StorageUnavailable
from retryledger.providers import HubSpotContacts

_EXAMPLE = Path(__file__).resolve().parents[3] / "examples/offline_delayed_visibility.py"
_CONTACTS = "https://api.hubapi.com/crm/objects/2026-09/contacts"
_MARKER = "retryledger_operation_id"
_FINGERPRINT = "retryledger_fingerprint"
_KEYS = {"operation_id", "state", "effect", "revision", "next_action_at"}
_FAILURE = {"error": "offline_delayed_visibility_failed"}
_START = datetime(2026, 1, 1, tzinfo=UTC)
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


class OfflineDelayedVisibility(TestCase):
    def setUp(self):
        self.example = runpy.run_path(str(_EXAMPLE))
        self.requests = []
        self.network_or_sleep = []
        self.folders = []
        self.closed_clients = []
        self.closed_providers = []
        self.reconciled = []
        self.reconciliation_request_counts = []
        self.histories = []
        self.second_response = "match"
        self.extra_attempt = False
        self.extra_rejected = 0
        self.extra_accepted = 0
        send = httpx.MockTransport.handle_request
        reconcile = Client.reconcile
        history = Client.history
        close_client = Client.close
        close_provider = HubSpotContacts.close

        def record(transport, request):
            self.requests.append(request)
            try:
                response = send(transport, request)
            except httpx.ReadTimeout:
                if self.extra_attempt:
                    # Simulate a hidden duplicate attempt whose exception gets swallowed.
                    self.requests.append(request)
                    try:
                        extra = send(transport, request)
                    except OperationError:
                        self.extra_rejected += 1
                    else:
                        self.extra_accepted += 1
                        extra.close()
                raise
            if len(self.requests) != 3 or self.second_response == "match":
                return response
            try:
                data = response.json()
                if self.second_response == "empty":
                    data["results"] = []
                    return httpx.Response(200, headers={"Retry-After": "10"}, json=data)
                field = _MARKER if self.second_response == "marker" else _FINGERPRINT
                original = data["results"][0]["properties"][field]
                data["results"][0]["properties"][field] = (
                    "1" if original[0] == "0" else "0"
                ) + original[1:]
                return httpx.Response(200, json=data)
            finally:
                response.close()

        def record_reconciliation(client, operation_id):
            before = len(self.requests)
            result = reconcile(client, operation_id)
            self.reconciliation_request_counts.append((before, len(self.requests)))
            self.reconciled.append(result)
            return result

        def record_history(client, operation_id):
            result = history(client, operation_id)
            self.histories.append(result)
            return result

        def record_client_close(client):
            close_client(client)
            self.closed_clients.append(client)

        def record_provider_close(provider):
            close_provider(provider)
            self.closed_providers.append(provider)

        def deny(*args, **kwargs):
            self.network_or_sleep.append("blocked")
            raise AssertionError("Unexpected external action")

        def directory():
            folder = TemporaryDirectory()
            self.folders.append(Path(folder.name))
            return folder

        self.enterContext(patch.object(httpx.MockTransport, "handle_request", record))
        self.enterContext(patch.object(httpx, "HTTPTransport", deny))
        self.enterContext(patch.object(httpx, "AsyncHTTPTransport", deny))
        self.enterContext(patch.object(socket, "socket", deny))
        self.enterContext(patch.object(socket, "getaddrinfo", deny))
        self.enterContext(patch.object(socket, "create_connection", deny))
        self.enterContext(patch.object(time, "sleep", deny))
        self.enterContext(patch.object(Client, "reconcile", record_reconciliation))
        self.enterContext(patch.object(Client, "history", record_history))
        self.enterContext(patch.object(Client, "close", record_client_close))
        self.enterContext(patch.object(HubSpotContacts, "close", record_provider_close))
        self.enterContext(
            patch.dict(self.example["example"].__globals__, {"TemporaryDirectory": directory})
        )
        self.addCleanup(self.assertEqual, self.network_or_sleep, [])

    def assert_cleaned(self, clients, providers):
        self.assertTrue(self.folders)
        self.assertTrue(all(not path.exists() for path in self.folders))
        self.assertEqual(len(self.closed_clients), clients)
        self.assertEqual(len({id(client) for client in self.closed_clients}), clients)
        self.assertEqual(len(self.closed_providers), providers)
        self.assertEqual(len({id(provider) for provider in self.closed_providers}), providers)

    def run_main(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.example["main"]()
        return code, out.getvalue(), err.getvalue()

    def assert_redacted_failure(self):
        code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(json.loads(err), _FAILURE)

    def assert_request_sequence(self):
        self.assertEqual(
            [(request.method, str(request.url)) for request in self.requests],
            [
                ("POST", _CONTACTS),
                ("POST", _CONTACTS + "/batch/read"),
                ("POST", _CONTACTS + "/batch/read"),
            ],
        )
        props = json.loads(self.requests[0].content)["properties"]
        self.assertEqual(props["email"], "delayed@example.invalid")
        self.assertRegex(props[_MARKER], r"^[0-9a-f]{32}$")
        self.assertRegex(props[_FINGERPRINT], r"^[0-9a-f]{64}$")
        for request in self.requests[1:]:
            self.assertEqual(
                json.loads(request.content),
                {
                    "idProperty": _MARKER,
                    "properties": [_MARKER, _FINGERPRINT],
                    "inputs": [{"id": props[_MARKER]}],
                },
            )
        return props

    def test_delayed_visibility_restarts_without_another_write(self):
        code, raw, err = self.run_main()
        self.assertEqual((code, err), (0, ""))
        report = json.loads(raw)
        props = self.assert_request_sequence()
        self.assertEqual(
            set(report),
            {
                "initial",
                "first_lookup",
                "after_reopen",
                "before_due",
                "recovered",
                "final_reload",
                "test_counters",
            },
        )
        self.assertEqual(report["test_counters"], {"writes": 1, "lookups": 2, "requests": 3})
        initial, first, recovered = (
            report["initial"],
            report["first_lookup"],
            report["recovered"],
        )
        for field in set(report) - {"test_counters"}:
            view = report[field]
            self.assertEqual(set(view), _KEYS)
            self.assertEqual(view["operation_id"], initial["operation_id"])
        self.assertEqual(UUID(initial["operation_id"]).hex, props[_MARKER])
        self.assertEqual((initial["state"], initial["effect"]), ("UNKNOWN", "UNRESOLVED"))
        self.assertIsNone(initial["next_action_at"])
        self.assertEqual((first["state"], first["effect"]), ("UNKNOWN", "UNRESOLVED"))
        self.assertEqual(first["next_action_at"], (_START + timedelta(seconds=10)).isoformat())
        self.assertEqual(first, report["after_reopen"])
        self.assertEqual(first, report["before_due"])
        self.assertEqual(
            (recovered["state"], recovered["effect"]), ("CONFIRMED", "VERIFIED_COMPLETION")
        )
        self.assertIsNone(recovered["next_action_at"])
        self.assertLess(initial["revision"], first["revision"])
        self.assertLess(first["revision"], recovered["revision"])
        self.assertEqual(report["final_reload"], recovered)
        self.assertEqual(len(self.reconciled), 3)  # First, early, then due.
        self.assertEqual(self.reconciliation_request_counts, [(1, 2), (2, 2), (2, 3)])
        miss, early, matched = self.reconciled
        self.assertEqual(miss, early)
        self.assertEqual(matched.updated_at, miss.next_action_at)
        self.assertEqual((miss.attempt_count, matched.attempt_count), (1, 1))
        self.assertEqual((miss.reconciliation_count, matched.reconciliation_count), (1, 2))
        self.assertIsNotNone(matched.reference)
        self.assertEqual(matched.reference.binding.identity.digest, props[_FINGERPRINT])
        self.assertEqual(self.histories[0], self.histories[1])
        self.assertEqual(self.histories[1], self.histories[2])
        self.assertEqual(self.histories[-1], self.histories[-2])
        self.assertEqual(tuple(event.kind.name for event in self.histories[-1]), _EVENTS)
        for sentinel in (
            "offline-signup-1",
            "offline-only",
            "delayed@example.invalid",
            "offline-delayed-visibility",
            _CONTACTS,
            _FINGERPRINT,
            props[_FINGERPRINT],
            _MARKER,
            props[_MARKER],
            str(matched.correlation_id),
            "reference",
        ):
            # The compact marker is excluded, while the allowed hyphenated operation ID remains.
            self.assertNotIn(sentinel, raw)
        self.assertNotIn('"456"', raw)
        self.assert_cleaned(4, 4)

    def test_second_empty_lookup_stays_unresolved_and_stops(self):
        self.second_response = "empty"
        self.assert_redacted_failure()
        self.assert_request_sequence()
        self.assertEqual(len(self.reconciled), 3)
        first, early, second = self.reconciled
        self.assertEqual(first, early)
        self.assertIs(second.state, State.UNKNOWN)
        self.assertIs(second.effect, Effect.UNRESOLVED)
        self.assertIsNone(second.reference)
        self.assertEqual(second.next_action_at, _START + timedelta(seconds=20))
        self.assertEqual((second.attempt_count, second.reconciliation_count), (1, 2))
        self.assertEqual(second.operation_id, first.operation_id)
        self.assert_cleaned(3, 3)

    def assert_conflicting_second_lookup(self, field):
        self.second_response = field
        self.assert_redacted_failure()
        self.assert_request_sequence()
        self.assertEqual(len(self.reconciled), 3)
        result = self.reconciled[-1]
        self.assertIs(result.state, State.MANUAL_REVIEW)
        self.assertIs(result.effect, Effect.UNRESOLVED)
        self.assertIsNone(result.reference)
        self.assertIsNone(result.next_action_at)
        self.assertEqual((result.attempt_count, result.reconciliation_count), (1, 2))
        self.assertEqual(result.operation_id, self.reconciled[0].operation_id)
        self.assert_cleaned(3, 3)

    def test_conflicting_fingerprint_cannot_confirm(self):
        self.assert_conflicting_second_lookup("fingerprint")

    def test_conflicting_operation_marker_cannot_confirm(self):
        self.assert_conflicting_second_lookup("marker")

    def test_hidden_extra_write_attempt_fails_closed(self):
        self.extra_attempt = True
        self.assert_redacted_failure()
        self.assertEqual([str(request.url) for request in self.requests], [_CONTACTS, _CONTACTS])
        self.assertEqual(self.reconciled, [])
        self.assertEqual((self.extra_rejected, self.extra_accepted), (1, 0))
        self.assert_cleaned(1, 1)

    def test_unexpected_endpoint_or_method_is_rejected(self):
        simulation = self.example["_SimulatedContacts"]
        for method, url in (("GET", _CONTACTS), ("POST", _CONTACTS + "/unknown")):
            with self.subTest(method=method, url=url):
                service = simulation()
                with self.assertRaises(OperationError):
                    service.handle(httpx.Request(method, url, json={}))
                self.assertEqual((service.requests, service.writes, service.lookups), (1, 0, 0))
                with self.assertRaises(OperationError):
                    service.require_counts(0, 0)

    def test_mismatched_lookup_input_and_extra_lookup_are_rejected(self):
        simulation = self.example["_SimulatedContacts"]
        props = {
            "email": "delayed@example.invalid",
            _MARKER: "1" * 32,
            _FINGERPRINT: "2" * 64,
        }
        for wrong_marker in (True, False):
            with self.subTest(wrong_marker=wrong_marker):
                service = simulation()
                with self.assertRaises(httpx.ReadTimeout):
                    service.handle(httpx.Request("POST", _CONTACTS, json={"properties": props}))
                lookup = httpx.Request(
                    "POST",
                    _CONTACTS + "/batch/read",
                    json={
                        "idProperty": _MARKER,
                        "properties": [_MARKER, _FINGERPRINT],
                        "inputs": [{"id": "3" * 32 if wrong_marker else props[_MARKER]}],
                    },
                )
                if not wrong_marker:
                    for expected in ([], [{"id": "456", "archived": False, "properties": props}]):
                        response = service.handle(lookup)
                        try:
                            self.assertEqual(response.json()["results"], expected)
                        finally:
                            response.close()
                with self.assertRaises(OperationError):
                    service.handle(lookup)
                lookups = 0 if wrong_marker else 2
                self.assertEqual(
                    (service.requests, service.writes, service.lookups), (2 + lookups, 1, lookups)
                )
                with self.assertRaises(OperationError):
                    service.require_counts(1, lookups)

    def test_storage_failure_stops_and_cleans_after_the_lost_write(self):
        with patch.object(
            Client, "reconcile", side_effect=StorageUnavailable("private-error-sentinel")
        ):
            self.assert_redacted_failure()
        self.assertEqual([str(request.url) for request in self.requests], [_CONTACTS])
        self.assert_cleaned(2, 2)

    def test_unsupported_sqlite_stops_before_the_first_request(self):
        with patch("sqlite3.sqlite_version_info", (3, 51, 2)):
            self.assert_redacted_failure()
        self.assertEqual(self.requests, [])
        self.assert_cleaned(0, 1)
