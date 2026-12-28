"""Offline provider contracts. No external credentials, live requests or DNS."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import httpx

from retryledger.application.execution import ExecutionEngine
from retryledger.application.recovery import RecoveryEngine
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import EvidenceBinding, Observation
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import Effect, State
from retryledger.infrastructure.providers._transport import (
    Bearer,
    ProviderError,
    _public,
    endpoint,
    utc,
)
from retryledger.infrastructure.providers.generic import GenericHTTP
from retryledger.infrastructure.providers.hubspot import HubSpotContacts
from retryledger.infrastructure.storage.recovery import SQLiteRecoveryLedger
from retryledger.ports.provider import Dispatch, Inputs
from retryledger.ports.reconciliation import LookupRequest

NOW = datetime(2026, 12, 26, tzinfo=UTC)
SECOND = timedelta(seconds=1)
BASE = "https://orders.example.org"
HUB = "https://api.hubapi.com"
PATH = "/crm/objects/2026-09/contacts"
SYNTHETIC = "offline-only-credential-159"
HTTP_KEY = OperationKey("shop", "http", "1729", "order-1")
HUB_KEY = OperationKey("shop", "hubspot", "1729", "person-1")
PROPS = {"email": "private@example.invalid", "firstname": "Test"}
DATA = {"properties": PROPS}
KEY = "retryledger_operation_id"
DIGEST = "retryledger_fingerprint"


def completed(request):
    return httpx.Response(
        201, json={"status": "completed", "idempotency_key": request.headers["Idempotency-Key"]}
    )


def contact(request):
    props = json.loads(request.content)["properties"]
    return {"archived": False, "id": "718", "properties": props}


def streamed(chunks):
    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            yield from chunks

    return httpx.Response(200, headers={"content-type": "application/json"}, stream=Stream())


class AdapterTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "providers.db"
        self.now = NOW
        self.ledger = SQLiteRecoveryLedger(self.path, create=True, clock=self.clock)
        self.requests = []
        self.respond = completed
        self.transport = httpx.MockTransport(self.handle)
        self.auth = Bearer(origin=BASE, account="1729", token=SYNTHETIC)
        self.http = self.enterContext(
            GenericHTTP(
                namespace="shop",
                account="1729",
                url=BASE + "/orders",
                credentials=lambda: self.auth,
                clock=self.clock,
                mock=self.transport,
            )
        )
        self.hub = self.enterContext(
            HubSpotContacts(
                namespace="shop",
                portal="1729",
                unique_property_verified=True,
                credentials=lambda: replace(self.auth, origin=HUB),
                clock=self.clock,
                mock=self.transport,
            )
        )

    def clock(self):
        return self.now

    def handle(self, request):
        self.requests.append(request)
        return self.respond(request)

    def submit(self, adapter, key, payload):
        engine = ExecutionEngine(self.ledger, adapter, worker_id=uuid4(), clock=self.clock)
        return engine.execute(adapter.intent(key, payload), Inputs(payload))

    def recover(self, adapter, oid):
        reopened = SQLiteRecoveryLedger(self.path, clock=self.clock)
        engine = RecoveryEngine(
            reopened,
            adapter,
            scope=adapter.lookup_scope(),
            worker_id=uuid4(),
            clock=self.clock,
        )
        return engine.reconcile(oid)

    def dispatch(self, hub=False):
        provider, key = (self.hub, HUB_KEY) if hub else (self.http, HTTP_KEY)
        return Dispatch(
            binding=EvidenceBinding(
                operation_id=uuid4(),
                identity=provider.intent(key, DATA).identity,
                revision=1,
                attempt_id=uuid4(),
            ),
            route=provider.capabilities(),
            payload_json=json.dumps(DATA).encode(),
            parameters_json=b"{}",
            lease_expires_at=self.now + 120 * SECOND,
            arrival_deadline=None,
        )

    def lookup(self):
        request = self.dispatch(True)
        return LookupRequest(
            scope=self.hub.lookup_scope(),
            binding=replace(request.binding, attempt_id=None),
            lookup_id=uuid4(),
            execution_ids=(request.binding.attempt_id,),
            lease_expires_at=request.lease_expires_at,
        )

    def test_generic_success_and_duplicate(self):
        result = self.submit(self.http, HTTP_KEY, DATA)
        self.assertEqual(result.state, State.SUCCEEDED)
        self.assertEqual(self.submit(self.http, HTTP_KEY, DATA), result)
        (request,) = self.requests
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), BASE + "/orders")
        self.assertEqual(json.loads(request.content), DATA)
        self.assertEqual(request.headers["authorization"], "Bearer " + SYNTHETIC)
        self.assertEqual(
            request.headers["idempotency-key"], self.http.intent(HTTP_KEY, DATA).identity.digest
        )
        self.assertNotIn("cookie", request.headers)
        self.assertEqual(
            request.extensions["timeout"], {"connect": 5, "read": 15, "write": 10, "pool": 5}
        )
        self.assertNotIn(SYNTHETIC, repr(self.auth) + repr(result))
        for file in self.path.parent.iterdir():
            data = file.read_bytes()
            self.assertNotIn(SYNTHETIC.encode(), data)
            self.assertNotIn(PROPS["email"].encode(), data)

    def test_generic_unconfirmed_response_needs_review(self):
        self.respond = lambda _: httpx.Response(200, json={"status": "completed"})
        result = self.submit(self.http, HTTP_KEY, DATA)
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertEqual(self.recover(self.http, result.operation_id).state, State.MANUAL_REVIEW)
        with self.assertRaises(ProviderError):
            self.http.reconcile(self.lookup())
        self.assertEqual(len(self.requests), 1)

    def test_no_redirect_or_cookie_reuse(self):
        self.respond = lambda _: httpx.Response(
            307,
            headers={"location": "https://other.example.org", "set-cookie": "id=do-not-forward"},
        )
        self.assertIsNone(self.http.execute(self.dispatch()).proof)
        self.assertEqual(len(self.requests), 1)
        self.respond = completed
        self.http.execute(self.dispatch())
        self.assertEqual([str(r.url) for r in self.requests], [BASE + "/orders"] * 2)
        self.assertNotIn("cookie", self.requests[-1].headers)

    def test_restricted_endpoints(self):
        for url in (
            "http://example.org/a",
            "https://test@example.org/a",
            "https://a.example:443/a",
            "https://localhost/a",
            "https://name.local/x",
            "https://127.0.0.1/a",
            "https://[::1]/x",
            BASE + "/a?b",
            BASE + "/x#y",
            BASE + "/a/../b",
            BASE + "//path",
            BASE + "/%2e%2e",
            "https://a..org/path",
            BASE + "/a\nb",
        ):
            with self.assertRaises(ValidationError):
                endpoint(url)
        with self.assertRaises(ValidationError):
            GenericHTTP(
                namespace="shop",
                account="1729",
                url=BASE + "/orders",
                credentials=lambda: self.auth,
                mock=object(),
            )

    def test_dns_guard_and_transport_configuration(self):
        public = (2, 1, 6, "", ("8.8.8.8", 443))
        private = (2, 1, 6, "", ("127.0.0.1", 443))
        with patch("socket.getaddrinfo", return_value=[]), self.assertRaises(ProviderError):
            _public("orders.example.org")
        with (
            patch("socket.getaddrinfo", return_value=[public, private]),
            self.assertRaises(ProviderError),
        ):
            _public("orders.example.org")
        with (
            patch("socket.getaddrinfo", return_value=[public]),
            patch("httpx.HTTPTransport", return_value=self.transport) as constructor,
            GenericHTTP(
                namespace="shop",
                account="1729",
                url=BASE + "/orders",
                credentials=lambda: self.auth,
                clock=self.clock,
            ) as provider,
        ):
            constructor.assert_called_once_with(verify=True, trust_env=False, retries=0)
            self.assertEqual(provider.execute(self.dispatch()).status, 201)

    def test_bad_credentials_and_rotation(self):
        original = self.auth
        for auth in (
            replace(original, origin=HUB),
            replace(original, account="other"),
            replace(original, token="bad\r\nheader"),
            replace(original, token=""),
        ):
            self.auth = auth
            with self.assertRaises(ProviderError) as error:
                self.http.execute(self.dispatch())
            self.assertNotIn(SYNTHETIC, str(error.exception))
        self.assertFalse(self.requests)
        self.auth = replace(original, token="rotated-test")
        self.http.execute(self.dispatch())
        self.assertEqual(self.requests[-1].headers["authorization"], "Bearer rotated-test")

    def test_invalid_dispatch_rejected_locally(self):
        request = self.dispatch()
        for change in (
            {"route": self.hub.capabilities()},
            {"parameters_json": b'{"q":1}'},
            {"payload_json": b"null"},
            {"payload_json": b'{"a":0,"a":1}'},
            {"payload_json": b"NaN"},
            {"payload_json": b"x" * 1048577},
            {"binding": replace(request.binding, attempt_id=None)},
            {"arrival_deadline": NOW + SECOND},
            {"lease_expires_at": NOW},
        ):
            with self.assertRaises(ProviderError):
                self.http.execute(replace(request, **change))
        with self.assertRaises(ValidationError):
            self.http.intent(HUB_KEY, DATA)
        self.assertFalse(self.requests)

    def test_expiry_while_fetching_credentials_and_after_close(self):
        def slow():
            self.now += 120 * SECOND
            return self.auth

        with (
            GenericHTTP(
                namespace="shop",
                account="1729",
                url=BASE + "/orders",
                credentials=slow,
                clock=self.clock,
                mock=self.transport,
            ) as adapter,
            self.assertRaises(ProviderError),
        ):
            adapter.execute(self.dispatch())
        with self.assertRaises(ProviderError):
            adapter.execute(self.dispatch())
        self.assertFalse(self.requests)

    def test_hubspot_rejects_deep_or_nonfinite_receipt_fields(self):
        for extra in (b"[" * 32 + b"1" + b"]" * 32, b"1e999"):

            def reply(request, value=extra):
                data = json.dumps(contact(request)).encode()[:-1] + b', "extra":' + value + b"}"
                return httpx.Response(
                    201, content=data, headers={"content-type": "application/json"}
                )

            self.respond = reply
            self.assertIsNone(self.hub.execute(self.dispatch(True)).proof)

    def test_inconsistent_framing_rejects_an_otherwise_valid_receipt(self):
        for headers in (
            {"content-length": "1"},
            {"content-length": "-1"},
            {"transfer-encoding": "chunked"},
            {"content-encoding": "gzip"},
        ):

            def reply(request, overrides=headers):
                response = completed(request)
                response.headers.update(overrides)
                return response

            self.respond = reply
            self.assertIsNone(self.http.execute(self.dispatch()).proof)

    def test_reject_unregistered_path_and_missing_status(self):
        self.assertIs(utc().tzinfo, UTC)
        with self.assertRaises(ProviderError):
            self.http._channel.post(".other.org/orders", b"{}", NOW + SECOND)
        self.assertFalse(self.requests)
        bad = httpx.Response(201)
        bad.status_code = None
        self.respond = lambda _: bad
        with self.assertRaises(ProviderError):
            self.http.execute(self.dispatch())
        self.assertTrue(bad.is_closed)

    def test_untrusted_response_shapes_and_statuses(self):
        replies = [
            httpx.Response(200, content=b"not-json"),
            httpx.Response(201, json={"status": "completed", "idempotency_key": "other"}),
            httpx.Response(200, headers={"content-type": "application/json"}, content=b"{"),
            httpx.Response(201, headers={"content-length": "4194305"}, json={}),
            httpx.Response(201, headers={"content-length": "bad"}, json={}),
            streamed([b" " * 4194304, b"x"]),
            streamed([b'{"status":"done","status":"completed"}']),
        ]
        for response in replies:
            self.respond = lambda _, item=response: item
            self.assertIsNone(self.http.execute(self.dispatch()).proof)
            self.assertTrue(response.is_closed)
        for status in (202, 204, 206, 207, 301, 400, 401, 403, 409, 500, 503):
            self.respond = lambda _, code=status: httpx.Response(code)
            self.assertIsNone(self.http.execute(self.dispatch()).proof)

    def test_streamed_receipt(self):
        def respond(request):
            raw = completed(request).content
            return streamed([raw[:12], raw[12:]])

        self.respond = respond
        self.assertEqual(
            self.http.execute(self.dispatch()).proof.observation, Observation.COMPLETION
        )

    def test_transport_failure_never_retries(self):
        def timeout(_):
            raise httpx.ReadTimeout(SYNTHETIC)

        self.respond = timeout
        result = self.submit(self.http, HTTP_KEY, DATA)
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertEqual(self.submit(self.http, HTTP_KEY, DATA), result)
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn(SYNTHETIC.encode(), self.path.read_bytes())

    def test_429_floor_and_pretransmission_cooldown(self):
        self.respond = lambda _: httpx.Response(429, headers={"Retry-After": "38"})
        one = self.submit(self.http, HTTP_KEY, DATA)
        self.assertEqual(one.state, State.UNKNOWN)
        self.assertEqual(one.next_action_at, NOW + 38 * SECOND)
        other = replace(HTTP_KEY, idempotency_key="second")
        two = self.submit(self.http, other, DATA)
        self.assertEqual(two.state, State.RETRYABLE)
        self.assertEqual(two.effect, Effect.VERIFIED_NO_EFFECT)
        self.assertFalse(self.hub.assess(self.ledger.get(two.operation_id)).check.retry_permitted)
        self.assertEqual(len(self.requests), 1)
        engine = ExecutionEngine(self.ledger, self.http, worker_id=uuid4(), clock=self.clock)
        plan = engine.schedule_retry(two.operation_id)
        self.assertEqual(plan.next_action_at, NOW + 38 * SECOND)
        with self.assertRaises(OperationError):
            engine.dispatch_scheduled(two.operation_id, Inputs(DATA))
        self.now = plan.next_action_at
        self.respond = completed
        done = engine.dispatch_scheduled(two.operation_id, Inputs(DATA))
        self.assertEqual(done.state, State.SUCCEEDED)
        self.assertEqual(len(self.requests), 2)

    def test_concurrent_local_cooldown(self):
        self.respond = lambda _: httpx.Response(429)
        barrier = Barrier(10, timeout=20)

        def send(_):
            barrier.wait()
            return self.http.execute(self.dispatch())

        with ThreadPoolExecutor(max_workers=10) as pool:
            replies = list(pool.map(send, range(10)))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual([item.status for item in replies].count(None), 9)
        self.assertEqual({item.retry_after for item in replies}, {"10"})

    def test_malformed_retry_after_fails_closed(self):
        self.respond = lambda _: httpx.Response(429, headers={"Retry-After": "-1"})
        result = self.submit(self.http, HTTP_KEY, DATA)
        self.assertEqual(result.state, State.MANUAL_REVIEW)
        with self.assertRaises(ProviderError):
            self.http.execute(self.dispatch())
        self.assertEqual(len(self.requests), 1)

    def test_hubspot_create_and_correlated_receipt(self):
        self.respond = lambda r: httpx.Response(201, json=contact(r))
        result = self.submit(self.hub, HUB_KEY, DATA)
        self.assertEqual(result.state, State.SUCCEEDED)
        self.assertEqual(result.reference.value, "718")
        (request,) = self.requests
        self.assertEqual(str(request.url), HUB + PATH)
        self.assertEqual(request.method, "POST")
        props = json.loads(request.content)["properties"]
        self.assertEqual(props[KEY], result.operation_id.hex)
        self.assertEqual(props[DIGEST], self.hub.intent(HUB_KEY, DATA).identity.digest)
        self.assertEqual(props["email"], PROPS["email"])
        self.assertNotIn(KEY, PROPS)
        self.assertNotIn("idempotency-key", request.headers)

    def test_hubspot_requires_verified_configuration_and_valid_properties(self):
        for portal, verified in (("bad", True), ("123", False)):
            with self.assertRaises(ValidationError):
                HubSpotContacts(
                    namespace="shop",
                    portal=portal,
                    credentials=lambda: self.auth,
                    unique_property_verified=verified,
                    mock=self.transport,
                )
        for invalid in (
            {},
            {"email": " "},
            {"firstname": 1},
            {KEY: "bad", "email": "a"},
            {DIGEST: "bad", "lastname": "b"},
            {"BadName": "a"},
            {"token": "bad"},
        ):
            with self.assertRaises(ValidationError):
                self.hub.intent(HUB_KEY, {"properties": invalid})
        with self.assertRaises(ValidationError):
            self.hub.intent(HUB_KEY, {"properties": PROPS, "associations": []})
        self.assertFalse(self.requests)

    def test_hubspot_lost_response_then_batch_lookup_after_restart(self):
        records = []

        def server(request):
            if request.url.path == PATH:
                records.append(contact(request))
                raise httpx.ReadTimeout(SYNTHETIC)
            return httpx.Response(200, json={"status": "COMPLETE", "results": records})

        self.respond = server
        lost = self.submit(self.hub, HUB_KEY, DATA)
        self.assertEqual(lost.state, State.UNKNOWN)
        done = self.recover(self.hub, lost.operation_id)
        self.assertEqual(done.state, State.CONFIRMED)
        self.assertEqual(done.reference.value, "718")
        self.assertEqual(self.submit(self.hub, HUB_KEY, DATA), done)
        self.assertEqual(len(records), 1)
        self.assertEqual(len(self.requests), 2)
        query = self.requests[-1]
        self.assertEqual(str(query.url), HUB + PATH + "/batch/read")
        self.assertEqual(
            json.loads(query.content),
            {
                "idProperty": KEY,
                "inputs": [{"id": lost.operation_id.hex}],
                "properties": [KEY, DIGEST],
            },
        )
        self.assertNotIn(PROPS["email"].encode(), query.content)
        self.assertNotIn(SYNTHETIC.encode(), self.path.read_bytes())
        self.assertNotIn(PROPS["email"].encode(), self.path.read_bytes())

    def test_hubspot_invalid_receipts_never_confirm(self):
        for index, invalid in enumerate(
            (
                None,
                {},
                {"archived": True},
                {"archived": False, "id": "bad"},
                {"archived": False, "id": "123", "properties": {KEY: "other"}},
            )
        ):
            self.respond = lambda _, row=invalid: httpx.Response(201, json=row)
            key = replace(HUB_KEY, idempotency_key=str(index))
            self.assertEqual(self.submit(self.hub, key, DATA).state, State.UNKNOWN)

    def test_hubspot_lookup_rejects_ambiguous_results(self):
        request = self.lookup()
        record = {
            "archived": False,
            "id": "718",
            "properties": {KEY: request.binding.operation_id.hex, DIGEST: "wrong"},
        }
        for data, expected in (
            ({"results": []}, Observation.INCONCLUSIVE),
            ({"results": [record]}, Observation.CONFLICTING),
            ({"results": [record, record]}, Observation.CONFLICTING),
            ({"errors": [{"x": 1}]}, Observation.PARTIAL),
            ({"numErrors": 1}, Observation.PARTIAL),
            ({"paging": {"next": "2"}}, Observation.PARTIAL),
        ):
            self.respond = lambda _, row=data: httpx.Response(
                200, json={"status": "COMPLETE", **row}
            )
            reply = self.hub.reconcile(request)
            self.assertFalse(reply.covers_all_attempts)
            self.assertEqual(reply.proof.observation, expected)
        self.respond = lambda _: httpx.Response(207)
        self.assertEqual(self.hub.reconcile(request).proof.observation, Observation.PARTIAL)

    def test_hubspot_absence_and_throttling_never_authorize_retry(self):
        self.respond = lambda _: httpx.Response(404)
        result = self.submit(self.hub, HUB_KEY, DATA)
        missing = self.recover(self.hub, result.operation_id)
        self.assertEqual(missing.state, State.UNKNOWN)
        self.now = missing.next_action_at
        self.respond = lambda _: httpx.Response(429, headers={"retry-after": "45"})
        delayed = self.recover(self.hub, result.operation_id)
        self.assertEqual(delayed.state, State.UNKNOWN)
        self.assertEqual(delayed.next_action_at, self.now + 45 * SECOND)
        self.assertEqual(self.recover(self.hub, result.operation_id), delayed)
        self.assertEqual(len(self.requests), 3)

    def test_hubspot_invalid_lookup_scope_fails_before_transport(self):
        lookup = self.lookup()
        for request in (
            replace(lookup, execution_ids=()),
            replace(lookup, scope=self.http.lookup_scope()),
            replace(lookup, binding=replace(lookup.binding, attempt_id=uuid4())),
        ):
            with self.assertRaises(ProviderError):
                self.hub.reconcile(request)
        self.assertFalse(self.requests)
