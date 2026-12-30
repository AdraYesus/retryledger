"""Offline contracts for the example's scoped observation and host-only decisions."""

import json
import runpy
import socket
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx

from retryledger import Client, Settings, testing
from retryledger.errors import OperationError, StorageUnavailable
from retryledger.providers import Bearer, GenericHTTP

_EXAMPLE = Path(__file__).resolve().parents[3] / "examples/offline_agent_workflow.py"
_CONTACT = {"properties": {"email": "ada@example.invalid"}}
_KEYS = {"operation_id", "state", "effect", "revision", "next_action_at"}
_CONTACT_URL = "https://api.hubapi.com/crm/objects/2026-09/contacts"
_ORDER_URL = "https://orders.example.invalid/orders"


class OfflineAgentWorkflow(TestCase):
    def setUp(self):
        self.example = runpy.run_path(str(_EXAMPLE))
        self.requests = []
        self.network = []
        self.folders = []
        send = httpx.MockTransport.handle_request

        def record(transport, request):
            self.requests.append(request)
            return send(transport, request)

        def deny(*args, **kwargs):
            self.network.append("network")
            raise AssertionError("Unexpected network access")

        def directory():
            folder = TemporaryDirectory()
            self.folders.append(Path(folder.name))
            return folder

        self.enterContext(patch.object(httpx.MockTransport, "handle_request", record))
        self.enterContext(patch.object(httpx, "HTTPTransport", deny))
        self.enterContext(patch.object(socket, "socket", deny))
        self.enterContext(patch.object(socket, "getaddrinfo", deny))
        self.enterContext(patch.object(testing, "TemporaryDirectory", directory))
        self.enterContext(
            patch.dict(
                self.example["uncorrelated_receipt"].__globals__, {"TemporaryDirectory": directory}
            )
        )
        self.addCleanup(self.assertEqual, self.network, [])

    def assert_status(self, view, state, effect):
        self.assertEqual(set(view), _KEYS)
        self.assertIs(type(view["operation_id"]), str)
        self.assertEqual(str(UUID(view["operation_id"])), view["operation_id"])
        self.assertIs(type(view["state"]), str)
        self.assertIs(type(view["effect"]), str)
        self.assertEqual((view["state"], view["effect"]), (state, effect))
        self.assertIs(type(view["revision"]), int)
        self.assertGreaterEqual(view["revision"], 0)
        if view["next_action_at"] is not None:
            self.assertIs(type(view["next_action_at"]), str)
            stamp = datetime.fromisoformat(view["next_action_at"])
            self.assertEqual(stamp.utcoffset(), timedelta(0))
        self.assertEqual(json.loads(json.dumps(view)), view)

    def assert_cleaned(self):
        self.assertTrue(self.folders)
        self.assertTrue(all(not path.exists() for path in self.folders))

    def test_both_offline_paths_and_output_shape(self):
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(self.example["main"](), 0)
        raw = out.getvalue()
        result = json.loads(raw)
        self.assertEqual(set(result), {"lost_contact", "uncorrelated_receipt"})
        contact, receipt = result["lost_contact"], result["uncorrelated_receipt"]
        self.assertEqual(set(contact), {"initial", "after_reopen", "refreshed", "test_counters"})
        self.assertEqual(set(receipt), {"initial", "refreshed", "test_counters"})
        for case, final, effect in (
            (contact, "CONFIRMED", "VERIFIED_COMPLETION"),
            (receipt, "MANUAL_REVIEW", "UNRESOLVED"),
        ):
            self.assert_status(case["initial"], "UNKNOWN", "UNRESOLVED")
            self.assert_status(case["refreshed"], final, effect)
            self.assertEqual(case["initial"]["operation_id"], case["refreshed"]["operation_id"])
            self.assertGreater(case["refreshed"]["revision"], case["initial"]["revision"])
        self.assertEqual(contact["initial"], contact["after_reopen"])
        self.assertNotEqual(contact["initial"]["operation_id"], receipt["initial"]["operation_id"])
        self.assertEqual(contact["test_counters"], {"writes": 1, "lookups": 1})
        self.assertEqual(receipt["test_counters"], {"requests": 1})
        self.assertEqual(
            [(r.method, str(r.url)) for r in self.requests],
            [
                ("POST", _CONTACT_URL),
                ("POST", _CONTACT_URL + "/batch/read"),
                ("POST", _ORDER_URL),
            ],
        )
        for sentinel in (
            "signup-1",
            "order-42",
            "ada@example.invalid",
            "other@example.invalid",
            "offline-only",
            "quantity",
            "idempotency_key",
            "retryledger_fingerprint",
            "correlation_id",
            "reference",
            _CONTACT_URL,
            _ORDER_URL,
        ):
            self.assertNotIn(sentinel, raw)
        self.assert_cleaned()
        self.assertEqual(len(set(self.folders)), 2)

    def test_projection_excludes_reference_correlation_and_non_status_fields(self):
        project = self.example["status"]
        with testing.lost_contact_response() as demo:
            first = demo.client.execute("private-key-sentinel", _CONTACT)
            raw = project(first)
            self.assert_status(raw, "UNKNOWN", "UNRESOLVED")
            self.assertIsNone(raw["next_action_at"])
            recovered = demo.client.reconcile(first.operation_id)
            self.assertIsNotNone(recovered.reference)
            correlation = uuid4()
            stamp = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
            # Synthetic projection fixture only, not an engine mutation.
            sample = replace(
                recovered,
                correlation_id=correlation,
                reference=replace(recovered.reference, value="private-reference-sentinel"),
                next_action_at=stamp,
            )
            with patch.object(Client, "find", side_effect=AssertionError("I/O in projection")):
                projected = project(sample)
            self.assert_status(projected, "CONFIRMED", "VERIFIED_COMPLETION")
            self.assertEqual(projected["next_action_at"], stamp.isoformat())
            self.assertIsNone(project(recovered)["next_action_at"])
            encoded = json.dumps(projected)
            for secret in (
                str(correlation),
                "private-reference-sentinel",
                "private-key-sentinel",
                recovered.reference.binding.identity.digest,
            ):
                self.assertNotIn(secret, encoded)
            self.assertEqual(len(self.requests), 2)

    def test_scoped_reader_reloads_without_using_consumer_json(self):
        bind = self.example["status_reader"]
        reconcile = self.example["_reconcile_unknown"]
        with testing.lost_contact_response() as demo:
            first = demo.client.execute("one", _CONTACT)
            old_client = demo.client
            client = demo.reopen()
            self.assertEqual(bind(old_client, "one")(), {"error": "operation_unavailable"})
            read = bind(client, "one")
            initial = read()
            self.assert_status(initial, "UNKNOWN", "UNRESOLVED")
            fabricated = read()
            fabricated.update(state="RETRYABLE", operation_id=str(uuid4()), revision=999)
            for value in (fabricated, "another-key", uuid4(), "execute"):
                with self.assertRaises(TypeError):
                    read(value)
            self.assertEqual(read(), initial)
            self.assertEqual((demo.writes, demo.lookups, len(self.requests)), (1, 0, 1))
            recovered = reconcile(client, "one", first)
            self.assertEqual(read(), self.example["status"](recovered))
            self.assert_status(initial, "UNKNOWN", "UNRESOLVED")
            self.assert_status(read(), "CONFIRMED", "VERIFIED_COMPLETION")
            with self.assertRaises(OperationError):
                reconcile(client, "one", first)
            with self.assertRaises(OperationError):
                reconcile(client, "absent", first)
            self.assertEqual((demo.writes, demo.lookups, len(self.requests)), (1, 1, 2))

    def test_missing_out_of_scope_and_known_errors_share_unavailable(self):
        bind = self.example["status_reader"]
        unavailable = {"error": "operation_unavailable"}
        origin = "https://scope.example.invalid"

        def provider(account, path):
            return GenericHTTP(
                namespace="private-namespace",
                account=account,
                url=origin + path,
                credentials=lambda: Bearer(
                    origin=origin, account=account, token="private-token-sentinel"
                ),
                mock=httpx.MockTransport(
                    lambda _: httpx.Response(201, json={"private-body-sentinel": True})
                ),
            )

        with TemporaryDirectory() as folder:
            settings = Settings(path=Path(folder) / "scoped.db")
            with (
                provider("private-account", "/orders") as owner,
                provider("other-account", "/orders") as other_account,
                provider("private-account", "/other") as other_route,
                Client(settings, owner, create=True) as client,
                Client(settings, other_account) as different_account,
                Client(settings, other_route) as different_route,
            ):
                key = "private-key"
                first = client.execute(key, {"description": "private-payload-sentinel"})
                view = bind(client, key)()
                self.assert_status(view, "UNKNOWN", "UNRESOLVED")
                for scoped, query in (
                    (client, "missing"),
                    (different_account, key),
                    (different_route, key),
                ):
                    self.assertEqual(bind(scoped, query)(), unavailable)
                for scoped in (different_account, different_route):
                    with self.assertRaises(OperationError):
                        scoped.get(first.operation_id)
                for method in ("find", "get"):
                    with patch.object(
                        Client, method, side_effect=StorageUnavailable("private-error-sentinel")
                    ):
                        self.assertEqual(bind(client, key)(), unavailable)
                for sentinel in (
                    "private-namespace",
                    "private-account",
                    "private-token-sentinel",
                    "private-body-sentinel",
                    "private-payload-sentinel",
                    "private-key",
                    "private-error-sentinel",
                ):
                    self.assertNotIn(sentinel, json.dumps([view, unavailable]))
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(client.get(first.operation_id), first)

    def test_failures_stop_without_replay_and_clean_temporary_resources(self):
        for scenario in ("lost_contact", "uncorrelated_receipt"):
            with (
                self.subTest(scenario=scenario),
                patch.object(
                    Client, "reconcile", side_effect=StorageUnavailable("private-error-sentinel")
                ),
                self.assertRaises(StorageUnavailable),
            ):
                self.example[scenario]()
            self.assert_cleaned()
            self.assertEqual(len(self.requests), 1)
            self.requests.clear()
        for error in (OperationError("private-error-sentinel"), RuntimeError("private-unexpected")):
            out, err = StringIO(), StringIO()
            with (
                patch.dict(
                    self.example["main"].__globals__,
                    {"example": self._failing(error)},
                ),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                self.assertEqual(self.example["main"](), 1)
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(json.loads(err.getvalue()), {"error": "offline_workflow_failed"})
        self.assertEqual(self.requests, [])

    @staticmethod
    def _failing(error):
        def fail():
            raise error

        return fail

    def test_unsupported_sqlite_is_rejected_without_requests(self):
        with patch("sqlite3.sqlite_version_info", (3, 51, 2)):
            for scenario in ("lost_contact", "uncorrelated_receipt"):
                with self.subTest(scenario=scenario), self.assertRaises(StorageUnavailable):
                    self.example[scenario]()
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(self.example["main"](), 1)
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(json.loads(err.getvalue()), {"error": "offline_workflow_failed"})
        self.assertEqual(self.requests, [])
        self.assert_cleaned()

    def test_unexpected_status_error_does_not_become_a_retry(self):
        with testing.lost_contact_response() as demo:
            read = self.example["status_reader"](demo.client, "one")
            demo.client.execute("one", _CONTACT)
            with (
                patch.object(Client, "find", side_effect=RuntimeError("unexpected")),
                self.assertRaises(RuntimeError),
            ):
                read()
            self.assertEqual((demo.writes, demo.lookups, len(self.requests)), (1, 0, 1))
