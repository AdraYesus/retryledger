"""Exercise the published interface against the actual adapter and ledger."""

import json
import socket
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import httpx

from retryledger import Client, Effect, State, testing
from retryledger.demo import run_demo
from retryledger.errors import OperationConflict, OperationError, StorageUnavailable
from retryledger.providers import HubSpotContacts

_CONTACT = {"properties": {"email": "ada@example.invalid"}}
_URL = "https://api.hubapi.com/crm/objects/2026-09/contacts"


class ContactSimulation(TestCase):
    def setUp(self):
        self.requests = []
        self.network = []
        send = httpx.MockTransport.handle_request

        def record(transport, request):
            self.requests.append(request)
            return send(transport, request)

        def deny(*args, **kwargs):
            self.network.append("network")
            raise AssertionError("Unexpected network access")

        self.enterContext(patch.object(httpx.MockTransport, "handle_request", record))
        self.enterContext(patch.object(httpx, "HTTPTransport", deny))
        self.enterContext(patch.object(socket, "socket", deny))
        self.enterContext(patch.object(socket, "getaddrinfo", deny))
        self.addCleanup(self.assertEqual, self.network, [])

    def test_exact_nine_lines(self):
        guide = Path(__file__).resolve().parents[3] / "docs/guides/developer-tools.md"
        section = guide.read_text(encoding="utf-8").split("## Recover a lost contact response")[1]
        code = section.split("```python\n")[1].split("```")[0]
        self.assertEqual(len(code.splitlines()), 9)
        self.assertEqual(code.splitlines()[0], "from retryledger import State, testing")
        exec(compile(code, str(guide), "exec", optimize=0), {})
        self.assertEqual(len(self.requests), 2)

    def test_reopen_and_repeat(self):
        with testing.lost_contact_response() as demo:
            writer = demo.client
            self.assertIs(type(writer), Client)
            folder = demo._settings.path.parent
            first = writer.execute("one", _CONTACT)
            self.assertEqual((first.state, first.effect), (State.UNKNOWN, Effect.UNRESOLVED))
            self.assertEqual((len(self.requests), demo.writes, demo.lookups), (1, 1, 0))
            self.assertEqual(writer.execute("one", _CONTACT), first)
            client = demo.reopen()
            self.assertIs(demo.client, client)
            self.assertIsNot(client, writer)
            with self.assertRaises(OperationError):
                writer.find("one")
            self.assertEqual(client.get(first.operation_id), first)
            self.assertEqual(len(self.requests), 1)
            found = client.reconcile(first.operation_id)
            self.assertEqual(found.operation_id, first.operation_id)
            self.assertEqual(found.state, State.CONFIRMED)
            self.assertEqual(found.effect, Effect.VERIFIED_COMPLETION)
            self.assertEqual((found.attempt_count, found.reconciliation_count), (1, 1))
            self.assertEqual(client.execute("one", _CONTACT), found)
            with self.assertRaises(OperationConflict):
                client.execute("one", {"properties": {"firstname": "Other"}})
            self.assertEqual(demo.reopen().get(first.operation_id), found)
            events = [e.kind.name for e in demo.client.history(first.operation_id)]
            self.assertEqual((demo.writes, demo.lookups), (1, 1))
            self.assertEqual([str(r.url) for r in self.requests], [_URL, _URL + "/batch/read"])
            create, lookup = (json.loads(r.content) for r in self.requests)
            props = create["properties"]
            self.assertEqual(props["retryledger_operation_id"], first.operation_id.hex)
            self.assertEqual(lookup["inputs"], [{"id": first.operation_id.hex}])
            last = demo.client
        self.assertFalse(folder.exists())
        with self.assertRaises(OperationError):
            last.find("one")
        with self.assertRaises(OperationError):
            demo.reopen()
        self.assertEqual(run_demo()["events"], events)

    def test_isolated_contexts_and_distinct_keys(self):
        with testing.lost_contact_response() as left, testing.lost_contact_response() as right:
            one = left.client.execute("one", _CONTACT)
            two = left.client.execute("two", _CONTACT)
            self.assertEqual(two.state, State.SUCCEEDED)
            self.assertNotEqual(one.operation_id, two.operation_id)
            self.assertEqual(left.reopen().reconcile(one.operation_id).state, State.CONFIRMED)
            self.assertEqual((left.writes, left.lookups), (2, 1))
            self.assertIsNone(right.client.find("one"))
            self.assertEqual((right.writes, right.lookups), (0, 0))
            with self.assertRaises(AttributeError):
                left.writes = 0
            with self.assertRaises(AttributeError):
                left.lookups = 0

    def test_corrupt_or_missing_evidence_never_confirms(self):
        for fault in ("marker", "digest", "duplicate", "partial", "hidden"):
            with self.subTest(fault=fault), testing.lost_contact_response() as demo:
                first = demo.client.execute("one", _CONTACT)
                rows = demo._service.rows
                if fault == "marker":
                    rows[0]["retryledger_operation_id"] = "0" * 32
                elif fault == "digest":
                    rows[0]["retryledger_fingerprint"] = "wrong"
                elif fault == "duplicate":
                    demo._service(self.requests[-1])
                    self.assertEqual(demo.writes, 2)
                elif fault == "partial":
                    rows[0].pop("retryledger_fingerprint")
                else:
                    rows.clear()
                result = demo.reopen().reconcile(first.operation_id)
                self.assertIn(result.state, (State.UNKNOWN, State.MANUAL_REVIEW))
                self.assertEqual(result.effect, Effect.UNRESOLVED)
                self.assertEqual(demo.lookups, 1)
                self.assertEqual(len(self.requests), 2)
                self.requests.clear()

    def test_rejected_routes(self):
        with testing.lost_contact_response() as demo:
            for method, url in (
                ("GET", _URL),
                ("POST", _URL + "?other=1"),
                ("POST", "https://other.invalid"),
                ("POST", _URL + "/other"),
            ):
                with self.assertRaises(ValueError):
                    demo._service(httpx.Request(method, url, json={}))
            with self.assertRaises(ValueError):
                demo._service(httpx.Request("POST", _URL + "/batch/read", json={"idProperty": "x"}))
            self.assertEqual((demo.writes, demo.lookups), (0, 1))

    def test_missing_ledger_or_guard_never_recreated(self):
        for suffix in ("", ".rlguard"):
            with self.subTest(suffix=suffix), testing.lost_contact_response() as demo:
                stale = demo.client
                missing = Path(str(demo._settings.path) + suffix)
                missing.unlink()
                with self.assertRaises(StorageUnavailable):
                    demo.reopen()
                self.assertFalse(missing.exists())
                with self.assertRaises(OperationError):
                    stale.find("one")
                with self.assertRaises(OperationError):
                    demo.reopen()
                with self.assertRaises(OperationError):
                    _ = demo.client
        self.assertEqual(self.requests, [])

    def test_partial_setup_and_body_failure(self):
        folders = []

        def fail(settings, provider, *, create):
            folders.append(settings.path.parent)
            raise StorageUnavailable("setup failed")

        with (
            patch.object(testing, "Client", fail),
            patch.object(HubSpotContacts, "close", autospec=True) as close,
            self.assertRaises(StorageUnavailable),
            testing.lost_contact_response(),
        ):
            self.fail("unexpected setup success")
        close.assert_called_once()
        self.assertFalse(folders[0].exists())
        with self.assertRaisesRegex(ValueError, "caller"), testing.lost_contact_response() as demo:
            folder = demo._settings.path.parent
            raise ValueError("caller")
        self.assertFalse(folder.exists())

    def test_cleanup_failure_is_visible(self):
        with (
            patch.object(HubSpotContacts, "close", side_effect=RuntimeError("cleanup")),
            self.assertRaisesRegex(RuntimeError, "cleanup"),
            testing.lost_contact_response() as demo,
        ):
            folder = demo._settings.path.parent
        self.assertFalse(folder.exists())

    def test_unsupported_sqlite_before_adapter(self):
        with (
            patch("sqlite3.sqlite_version_info", (3, 51, 2)),
            patch.object(testing, "HubSpotContacts") as provider,
            self.assertRaisesRegex(StorageUnavailable, r"3\.51\.2.*3\.51\.3.*3\.44\.6.*3\.50\.7"),
            testing.lost_contact_response(),
        ):
            self.fail("unsupported SQLite accepted")
        provider.assert_not_called()
