"""BUILD-010B. Private controls for D04-D06 and Q02-Q04, never a release verdict."""

import json
import os
import socket
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import httpx

from retryledger.config.settings import Settings
from retryledger.domain.errors import OperationError
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.operation import OperationResult
from retryledger.domain.records import EventKind, OperationEvent
from retryledger.infrastructure.providers._transport import Bearer
from retryledger.infrastructure.providers.hubspot import HubSpotContacts
from retryledger.infrastructure.storage.sqlite import SQLiteLedger
from retryledger.ports.storage import Start, StorageUnavailable
from retryledger.sdk import Client

NOW = datetime(2026, 12, 29, tzinfo=UTC)
TICK = timedelta(microseconds=1)
ORIGIN = "https://api.hubapi.com"
CREATE = ORIGIN + "/crm/objects/2026-09/contacts"
KEY = "signup-1"
MARKER = "retryledger_operation_id"
DIGEST = "retryledger_fingerprint"
# Frozen v1 fixture for demo / hubspot / 1729 / signup-1, create contacts, no parameters.
FINGERPRINT = "adc3e67fdfc1f0898db47c327394b68724d8c0daeae357a0c3766ff998fcb9bd"


def payload():
    return {"properties": {"email": "person@example.invalid"}}


@dataclass(frozen=True)
class Trace:
    result: OperationResult
    history: tuple[OperationEvent, ...]
    service: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Expected:
    state: State
    events: str
    service: str
    counts: tuple[int, int, int]  # Sends, effects, reads.


STARTED = "REGISTERED CLAIM_ACQUIRED EXECUTION_STARTED"
LOST = STARTED + " EXECUTION_UNKNOWN"
EXPIRED = STARTED + " CLAIM_EXPIRED"
LOOKUP = " CLAIM_ACQUIRED RECONCILIATION_STARTED RECONCILIATION_COMPLETED"
D04 = Expected(State.UNKNOWN, LOST + LOOKUP, "send timeout read empty", (1, 0, 1))
D05 = Expected(State.CONFIRMED, LOST + LOOKUP, "send save timeout read match", (1, 1, 1))
HIDDEN = Expected(State.UNKNOWN, LOST + LOOKUP, "send save timeout read empty", (1, 1, 1))
D06 = Expected(
    State.CONFIRMED, LOST + LOOKUP * 2, "send save timeout read empty read match", (1, 1, 2)
)
RUNNING = Expected(State.EXECUTING, STARTED, "", (0, 0, 0))
Q04 = Expected(State.CONFIRMED, EXPIRED + LOOKUP, "send save read match", (1, 1, 1))


def require(condition: bool, reason: str) -> None:
    if condition is not True:
        raise AssertionError(reason)


def verify(trace: Trace, expected: Expected) -> None:
    """Compare three independent observations. Never derive expectations from the service."""
    result, history = trace.result, trace.history
    require(result.state is expected.state, f"wrong state: {result.state}")
    kinds = [event.kind.name for event in history]
    require(kinds == expected.events.split(), f"wrong event order: {kinds}")
    revision = 0
    started = set()
    for index, event in enumerate(history, 1):
        require(event.operation_id == result.operation_id, "wrong history identity")
        require(event.sequence == index, "wrong sequence")
        if index > 1 and history[index - 2].kind is not EventKind.CLAIM_ACQUIRED:
            revision += 1
        require(event.revision == revision, "wrong event revision")
        if event.kind in (EventKind.EXECUTION_STARTED, EventKind.RECONCILIATION_STARTED):
            require(event.attempt_id is not None and event.attempt_id not in started, "attempt")
            started.add(event.attempt_id)
        if index > 1 and event.kind is not EventKind.CLAIM_ACQUIRED:
            require(event.attempt_id == history[index - 2].attempt_id, "attempt mismatch")
    require(type(result.revision) is int and result.revision == revision, "wrong revision")
    service = [kind for kind, _ in trace.service]
    require(service == expected.service.split(), f"wrong service order: {service}")
    for _, marker in trace.service:
        require(marker == result.operation_id.hex, "wrong service identity")
    counts = tuple(service.count(kind) for kind in ("send", "save", "read"))
    require(counts == expected.counts, "wrong service counts")
    for n, want in (
        (result.attempt_count, kinds.count("EXECUTION_STARTED")),
        (result.reconciliation_count, kinds.count("RECONCILIATION_STARTED")),
    ):
        require(type(n) is int and n == want, "corrupt count")
    ref = result.reference
    if expected.state is State.CONFIRMED:
        require(result.effect is Effect.VERIFIED_COMPLETION, "missing completion")
        require(ref is not None and ref.value == "718", "wrong contact")
        binding = ref.binding
        require(binding.operation_id == result.operation_id, "wrong reference identity")
        require(binding.attempt_id is None and binding.revision == revision - 1, "lookup scope")
        require(binding.identity.key == OperationKey("demo", "hubspot", "1729", KEY), "route")
        require(binding.identity.digest == FINGERPRINT, "wrong fingerprint")
    else:
        effect = Effect.VERIFIED_NO_EFFECT if expected.state is State.PENDING else Effect.UNRESOLVED
        require(result.effect is effect and ref is None, "unearned evidence")


class Service:
    """Append-only synthetic events. A new worker reads the same file after process exit."""

    def __init__(self, folder, scenario):
        require(scenario in ("drop", "lag", "save"), "invalid fault script")
        self.path = folder / "service.jsonl"
        self.scenario = scenario
        self.after_save = None

    def events(self):
        return tuple(tuple(json.loads(line)) for line in self.path.read_bytes().splitlines())

    def record(self, kind, marker):
        with self.path.open("ab") as log:
            log.write(json.dumps([kind, marker]).encode() + b"\n")
            log.flush()
            os.fsync(log.fileno())

    def __call__(self, request):
        try:
            require(request.method == "POST", "unexpected method")
            require(request.headers["authorization"] == "Bearer offline-1729", "account")
            body = json.loads(request.content)
            if str(request.url) == CREATE:
                props = body["properties"]
                marker = props[MARKER]
                self.record("send", marker)
                require(UUID(hex=marker).hex == marker, "invalid marker")
                expected = {**payload()["properties"], MARKER: marker, DIGEST: FINGERPRINT}
                require(body == {"properties": expected}, "invalid create")
                if self.scenario != "drop":
                    self.record("save", marker)
                    if self.after_save is not None:
                        self.after_save()
                self.record("timeout", marker)
            else:
                require(str(request.url) == CREATE + "/batch/read", "unexpected route")
                marker = body["inputs"][0]["id"]
                self.record("read", marker)
                require(body["idProperty"] == MARKER, "lookup property")
                require(body["properties"] == [MARKER, DIGEST], "lookup fields")
                require(body["inputs"] == [{"id": marker}], "lookup target")
                require(set(body) == {"idProperty", "properties", "inputs"}, "extra field")
                events = self.events()
                saved = [value for kind, value in events if kind == "save"]
                visible = self.scenario != "lag" or ("empty", marker) in events
                rows = [
                    {
                        "id": str(718 + i),
                        "archived": False,
                        "properties": {MARKER: value, DIGEST: FINGERPRINT},
                    }
                    for i, value in enumerate(saved)
                    if visible and value == marker
                ]
                self.record("match" if rows else "empty", marker)
                return httpx.Response(200, json={"status": "COMPLETE", "results": rows})
        except Exception:
            # Provider exceptions can become UNKNOWN. Preserve a separate failure signal.
            self.record("invalid", "")
            raise
        raise httpx.ReadTimeout("synthetic lost response")


@contextmanager
def offline(service):
    def deny(*args, **kwargs):
        service.record("network", "")
        raise AssertionError("unexpected network access")

    with (
        patch.object(socket, "getaddrinfo", deny),
        patch.object(socket, "socket", deny),
        patch.object(httpx.HTTPTransport, "handle_request", deny),
    ):
        yield


class Trial:
    def __init__(self, folder, scenario):
        self.now = NOW
        self.settings = Settings(path=folder / "ledger.db")
        self.service = Service(folder, scenario)

    def clock(self):
        return self.now

    def observe(self, request):
        # A second connection must see the live, committed attempt before service entry.
        try:
            peer = SQLiteLedger(self.settings.path, clock=self.clock)
            require(peer.storage_incident() is None, "guard armed at dispatch")
            op = peer.find(OperationKey("demo", "hubspot", "1729", KEY))
            require(op is not None and op.intent.identity.digest == FINGERPRINT, "intent")
            require(len(op.attempts) == 1, "expected a single write attempt")
            if str(request.url) == CREATE:
                require(op.state is State.EXECUTING, "write outside execution")
                attempt = op.attempts[0]
            else:
                require(op.state is State.RECONCILING, "lookup outside reconciliation")
                attempt = op.reconciliations[-1]
            require(op.claim == attempt.claim and op.claim.is_live(now=self.now), "lease")
            require(op.claim.fence == 1 + len(op.reconciliations), "wrong fence")
            require(op.events[-1].attempt_id == attempt.attempt_id, "start not visible")
        except Exception:
            self.service.record("invalid", "")
            raise
        return self.service(request)

    @contextmanager
    def open(self, *, create=False):
        with (
            HubSpotContacts(
                namespace="demo",
                portal="1729",
                credentials=lambda: Bearer(origin=ORIGIN, account="1729", token="offline-1729"),
                unique_property_verified=True,
                clock=self.clock,
                mock=httpx.MockTransport(self.observe),
            ) as provider,
            Client(self.settings, provider, create=create, clock=self.clock) as client,
        ):
            yield client
        require(provider._channel._closed, "adapter leak")
        try:
            client.find(KEY)
        except OperationError:
            return
        raise AssertionError("closed client still active")

    def snapshot(self, client):
        result = client.find(KEY)
        require(result is not None, "lost operation")
        require(client.get(result.operation_id) == result, "inconsistent reload")
        return Trace(result, client.history(result.operation_id), self.service.events())


@contextmanager
def trial(scenario):
    with TemporaryDirectory() as name:
        folder = Path(name)
        case = Trial(folder, scenario)
        case.service.path.touch(exist_ok=False)
        with offline(case.service):
            yield case
        names = {p.name for p in folder.iterdir()}
        require({"ledger.db", "ledger.db.rlguard", "service.jsonl"} <= names, "missing evidence")
        allowed = {
            "ledger.db",
            "ledger.db.rlguard",
            "ledger.db-shm",
            "ledger.db-wal",
            "service.jsonl",
        }
        require(names <= allowed, "unexpected file")
        require(all(k not in ("network", "invalid") for k, _ in case.service.events()), "fault")
    require(not folder.exists(), "temporary directory survived")


def interrupt(folder, phase):
    """Child only. Terminate at a named transaction boundary, never on a timer."""
    case = Trial(Path(folder), "save")
    with offline(case.service), case.open() as client:
        ledger = client._ledger
        apply = ledger.apply

        class Boundary(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql == "COMMIT":
                    require(ledger._db.guard.blocked(), "guard not armed")
                    count = super().execute("SELECT count(*) FROM operation_attempts").fetchone()
                    require(count == (1,), "not the start transaction")
                    if phase == "before":
                        os._exit(71)
                cursor = super().execute(sql, *args, **kwargs)
                if sql == "COMMIT" and phase == "after":
                    os._exit(72)
                return cursor

        def start(op, change):
            require(isinstance(change, Start), "expected start")
            connect = partial(sqlite3.connect, factory=Boundary)
            with patch.object(sqlite3, "connect", connect):
                return apply(op, change)

        if phase == "exit":
            case.service.after_save = partial(os._exit, 74)
            client.execute(KEY, payload())
        else:
            with patch.object(ledger, "apply", start):
                client.execute(KEY, payload())
        raise AssertionError("missed interruption")


def crash(case, phase, code):
    entry = (
        "import sys, runpy; sys.path.insert(0, sys.argv[1]); "
        "runpy.run_path(sys.argv[2])['interrupt'](sys.argv[3], sys.argv[4])"
    )
    test = Path(__file__).resolve()
    src = test.parents[2] / "src"
    folder = case.settings.path.parent
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", entry, str(src), str(test), str(folder), phase],
        cwd=folder,
        timeout=30,
        capture_output=True,
        check=False,
    )
    require(child.returncode == code, f"{phase}: exit {child.returncode}, {child.stderr!r}")


class RecoveryControls(TestCase):
    def check(self, case, client, result, expected):
        trace = case.snapshot(client)
        self.assertEqual(trace.result, result)
        verify(trace, expected)
        return trace

    def test_d04_empty_search_after_dropped_create(self):
        with trial("drop") as case:
            with case.open(create=True) as writer:
                lost = writer.execute(KEY, payload())
                before = Expected(State.UNKNOWN, LOST, "send timeout", (1, 0, 0))
                saved = self.check(case, writer, lost, before)
            with case.open() as reader:
                self.assertEqual(case.snapshot(reader), saved)
                result = reader.reconcile(lost.operation_id)
                empty = self.check(case, reader, result, D04)
                self.check_delay(case, result)
                with self.assertRaisesRegex(OperationError, "retryable"):
                    reader.schedule_retry(result.operation_id)
                self.assertEqual(case.snapshot(reader), empty)

    def test_d05_lost_response_survives_repeats(self):
        with trial("save") as case:
            with case.open(create=True) as writer:
                lost = writer.execute(KEY, payload())
                before = Expected(State.UNKNOWN, LOST, "send save timeout", (1, 1, 0))
                saved = self.check(case, writer, lost, before)
                self.assertEqual(writer.execute(KEY, payload()), lost)
                self.assertEqual(case.snapshot(writer), saved)
            with case.open() as reader:
                self.assertEqual(case.snapshot(reader), saved)
                result = reader.reconcile(lost.operation_id)
                final = self.check(case, reader, result, D05)
                self.assertEqual(reader.execute(KEY, payload()), result)
                self.assertEqual(case.snapshot(reader), final)
            with case.open() as reopened:
                self.assertEqual(case.snapshot(reopened), final)
                self.assertEqual(
                    reopened._ledger.submissions(lost.operation_id),
                    (EventKind.REGISTERED, EventKind.DUPLICATE, EventKind.DUPLICATE),
                )

    def check_delay(self, case, result):
        delay = result.next_action_at - case.now
        self.assertIn(delay, (timedelta(seconds=1), timedelta(seconds=2)))

    def test_d06_delayed_visibility_across_restart(self):
        with trial("lag") as case:
            with case.open(create=True) as writer:
                lost = writer.execute(KEY, payload())
                before = Expected(State.UNKNOWN, LOST, "send save timeout", (1, 1, 0))
                self.check(case, writer, lost, before)
                result = writer.reconcile(lost.operation_id)
                empty = self.check(case, writer, result, HIDDEN)
                self.check_delay(case, result)
                with self.assertRaisesRegex(OperationError, "retryable"):
                    writer.schedule_retry(lost.operation_id)
                case.now = result.next_action_at - TICK
                self.assertEqual(writer.reconcile(lost.operation_id), result)
                self.assertEqual(case.snapshot(writer), empty)
            with case.open() as reader:
                self.assertEqual(case.snapshot(reader), empty)
                case.now = result.next_action_at
                found = reader.reconcile(lost.operation_id)
                final = self.check(case, reader, found, D06)
                # A real success attached to the earlier empty read must be rejected.
                premature = replace(empty, result=found)
                with self.assertRaisesRegex(AssertionError, "wrong state"):
                    verify(premature, HIDDEN)
                self.assertEqual(final.history[: len(empty.history)], empty.history)

    def expire(self, case, client, active):
        trace = case.snapshot(client)
        verify(trace, active)
        result = trace.result
        oid = result.operation_id
        op = client._ledger.get(oid)
        self.assertEqual(op.claim, op.attempts[0].claim)
        self.assertEqual(op.claim.expires_at, NOW + timedelta(seconds=case.settings.lease_seconds))
        self.assertIsNone(client._ledger.storage_incident())
        case.now = op.claim.expires_at - TICK
        self.assertEqual(client.recover(oid), result)
        self.assertEqual(case.snapshot(client), trace)
        case.now = op.claim.expires_at
        unknown = client.recover(oid)
        expected = replace(active, state=State.UNKNOWN, events=EXPIRED)
        expired = self.check(case, client, unknown, expected)
        self.assertEqual(expired.history[:-1], trace.history)
        self.assertEqual(unknown.updated_at, case.now)
        self.assertEqual(unknown.operation_id, oid)
        return expired

    def test_q02_lost_start_ack_and_unreadable_reload(self):
        with trial("save") as case:
            with case.open(create=True) as writer:
                ledger = writer._ledger
                apply = ledger.apply

                def lose_ack(op, change):
                    self.assertIsInstance(change, Start)
                    saved = apply(op, change)
                    self.assertIsNone(ledger.storage_incident())
                    self.assertEqual(ledger.get(op.operation_id), saved)
                    raise StorageUnavailable("lost start acknowledgement")

                with (
                    patch.object(ledger, "apply", lose_ack),
                    self.assertRaisesRegex(StorageUnavailable, "lost start acknowledgement"),
                ):
                    writer.execute(KEY, payload())
                original = case.snapshot(writer)
                verify(original, RUNNING)
            with case.open() as reader:
                fault = StorageUnavailable("unreadable")
                with (
                    patch.object(reader._ledger, "get", side_effect=fault),
                    self.assertRaisesRegex(StorageUnavailable, "unreadable"),
                ):
                    reader.recover(original.result.operation_id)
                self.assertEqual(case.snapshot(reader), original)
                expired = self.expire(case, reader, RUNNING)
            with case.open() as peer:
                self.assertEqual(case.snapshot(peer), expired)
                self.assertEqual(peer.execute(KEY, payload()), expired.result)
                self.assertEqual(case.snapshot(peer), expired)

    def check_interruption(self, phase, code, expected):
        with trial("save") as case, case.open(create=True) as peer:
            crash(case, phase, code)
            with case.open() as reader:
                incident = reader._ledger.storage_incident()
                self.assertIsNotNone(incident)
                saved = case.snapshot(reader)
                verify(saved, expected)
                self.assertEqual(peer._ledger.storage_incident(), incident)
                with self.assertRaisesRegex(StorageUnavailable, "suspended"):
                    peer.execute(KEY, payload())
                self.assertEqual(case.snapshot(peer), saved)
                self.assertEqual(reader._ledger.storage_incident(), incident)
                # Never clear this incident. Cleanup owns only the disposable trial directory.

    def test_q03_exit_before_start_commit(self):
        pending = Expected(State.PENDING, "REGISTERED", "", (0, 0, 0))
        self.check_interruption("before", 71, pending)

    def test_q03_exit_after_start_commit(self):
        self.check_interruption("after", 72, RUNNING)

    def test_q04_exit_after_save_before_finish(self):
        with trial("save") as case:
            with case.open(create=True):
                crash(case, "exit", 74)
            with case.open() as reader:
                active = replace(RUNNING, service="send save", counts=(1, 1, 0))
                expired = self.expire(case, reader, active)
            with case.open() as worker:
                self.assertEqual(case.snapshot(worker), expired)
                result = worker.recover(expired.result.operation_id)
                final = self.check(case, worker, result, Q04)
                self.assertEqual(final.history[: len(expired.history)], expired.history)
            with case.open() as peer:
                self.assertEqual(case.snapshot(peer), final)

    def test_unexpected_route_and_network_attempt_remain_visible(self):
        with TemporaryDirectory() as name:
            service = Service(Path(name), "save")
            headers = {"Authorization": "Bearer offline-1729"}
            request = httpx.Request("POST", ORIGIN + "/unexpected", headers=headers, json={})
            with self.assertRaisesRegex(AssertionError, "unexpected route"):
                service(request)
            with offline(service), self.assertRaisesRegex(AssertionError, "network access"):
                socket.socket()
            self.assertEqual(service.events(), (("invalid", ""), ("network", "")))

    def test_reject_corrupt_observations_after_restart(self):
        with trial("save") as case:
            with case.open(create=True) as writer:
                lost = writer.execute(KEY, payload())
                writer.reconcile(lost.operation_id)
            with case.open() as peer:
                valid = case.snapshot(peer)
            verify(valid, D05)
            result = valid.result
            events = valid.service
            ref = result.reference
            wrong = replace(ref.binding, operation_id=result.correlation_id)
            corrupt = replace(result, reference=replace(ref, binding=wrong))
            for reason, trace in (
                ("service order", replace(valid, service=events[:2] + events[1:])),
                ("service order", replace(valid, service=events[:1] + events)),
                ("service order", replace(valid, service=events[:1] + events[2:])),
                ("service identity", replace(valid, service=(("send", "wrong"), *events[1:]))),
                ("reference identity", replace(valid, result=corrupt)),
                ("event order", replace(valid, history=valid.history[1:])),
                ("event order", replace(valid, history=valid.history[::-1])),
                ("wrong state", replace(valid, result=lost)),
                ("wrong contact", replace(valid, result=replace(result, reference=None))),
            ):
                with self.subTest(reason=reason), self.assertRaisesRegex(AssertionError, reason):
                    verify(trace, D05)
            for count in (True, 1.0, -1, 2):
                for field in ("attempt_count", "reconciliation_count"):
                    changed = replace(result, **{field: count})
                    with (
                        self.subTest(field=field, count=count),
                        self.assertRaisesRegex(AssertionError, "count"),
                    ):
                        verify(replace(valid, result=changed), D05)
