"""Offline public API, host authorization, recovery, inspection and example contracts."""

import json
import runpy
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import httpx
from pydantic import ValidationError as InvalidSettings

from retryledger.cli.commands import main
from retryledger.config.settings import Settings
from retryledger.demo import run_demo
from retryledger.domain.errors import OperationConflict, OperationError, ValidationError
from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.records import EventKind
from retryledger.infrastructure.providers._transport import Bearer
from retryledger.infrastructure.providers.generic import GenericHTTP
from retryledger.infrastructure.storage.recovery import SQLiteRecoveryLedger
from retryledger.ports.provider import Inputs
from retryledger.ports.storage import StaleSnapshot, StorageUnavailable
from retryledger.sdk import CancelReason, Client

ORIGIN = "https://shop.example.org"
PAYLOAD = {"order": "private-business-value"}
KEY = "private-submission-key"
ACTOR = UUID(int=72)


class ToolingTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test ledger #1.sqlite"
        self.settings = Settings(path=self.path, batch_size=1)
        self.now = datetime(2026, 12, 26, tzinfo=UTC)
        self.calls = 0
        self.status = 201
        self.provider = self.adapter()
        self.client = self.open_client(create=True)

    def clock(self):
        return self.now

    def handle(self, request):
        self.calls += 1
        if self.status == 429:
            return httpx.Response(429, headers={"retry-after": "30"})
        return httpx.Response(
            self.status,
            json={"status": "completed", "idempotency_key": request.headers["Idempotency-Key"]},
        )

    def adapter(self, account="1729", path="/orders", namespace="shop"):
        return self.enterContext(
            GenericHTTP(
                namespace=namespace,
                account=account,
                url=ORIGIN + path,
                credentials=lambda: Bearer(
                    origin=ORIGIN, account=account, token="offline-test-only"
                ),
                clock=self.clock,
                mock=httpx.MockTransport(self.handle),
            )
        )

    def open_client(self, provider=None, **kwargs):
        return self.enterContext(
            Client(self.settings, provider or self.provider, clock=self.clock, **kwargs)
        )

    def held(self):
        self.status = 429
        self.client.execute("first", PAYLOAD)
        return self.client.execute(KEY, PAYLOAD)

    def test_configuration_rejects_coercions_and_unknown_fields(self):
        for item in (
            {"lease_seconds": True},
            {"batch_size": 101},
            {"timeout_ms": -1},
            {"lease_seconds": 0},
            {"batch_size": "10"},
            {"token": "do-not-print"},
        ):
            with self.assertRaises(InvalidSettings) as caught:
                Settings(path=self.path, **item)
            self.assertNotIn("do-not-print", str(caught.exception))
        with self.assertRaises(InvalidSettings):
            self.settings.timeout_ms = 12
        with self.assertRaises(InvalidSettings):
            Client(self.settings.model_copy(update={"batch_size": 999}), self.provider)
        self.assertNotIn(str(self.path), repr(self.settings))

    def test_file_creation_requires_opt_in_and_never_replaces(self):
        missing = self.path.with_name("missing.sqlite")
        with self.assertRaises(StorageUnavailable):
            Client(Settings(path=missing), self.provider)
        self.assertFalse(missing.exists())
        with self.assertRaises(StorageUnavailable):
            self.open_client(create=True)

    def test_restart_and_duplicate(self):
        self.assertIsNone(self.client.find(KEY))
        done = self.client.execute(KEY, PAYLOAD)
        self.assertEqual(done.state, State.SUCCEEDED)
        self.client.close()
        self.client.close()
        with self.assertRaises(OperationError):
            self.client.get(done.operation_id)
        again = self.open_client()
        self.assertEqual(again.get(done.operation_id), done)
        self.assertEqual(again.find(KEY), done)
        self.assertEqual(again.execute(KEY, PAYLOAD), done)
        with self.assertRaises(OperationConflict):
            again.execute(KEY, {"order": 3})
        self.assertEqual(self.calls, 1)

    def test_cross_scope_access_and_recovery_are_blocked(self):
        self.status = 503
        oid = self.client.execute(KEY, PAYLOAD).operation_id
        for adapter in (
            self.adapter(account="45"),
            self.adapter(path="/new"),
            self.adapter(namespace="other"),
        ):
            client = self.open_client(adapter)
            self.assertIsNone(client.find(KEY))
            self.assertFalse(client.process_due())
            for method in (client.get, client.history, client.recover, client.schedule_retry):
                with self.assertRaises(OperationError):
                    method(oid)
        self.assertEqual(self.client.get(oid).state, State.UNKNOWN)
        self.assertEqual(self.calls, 1)

    def test_changed_or_unavailable_route_blocks_access(self):
        scope = self.provider.lookup_scope()
        with (
            patch.object(self.provider, "lookup_scope", return_value=replace(scope, namespace="x")),
            self.assertRaises(OperationError),
        ):
            self.client.execute(KEY, PAYLOAD)
        with (
            patch.object(self.provider, "capabilities", side_effect=RuntimeError("sensitive")),
            self.assertRaises(OperationError) as caught,
        ):
            self.client.process_due()
        self.assertNotIn("sensitive", str(caught.exception))
        self.assertEqual(self.calls, 0)

    def test_wrong_intent_never_registers(self):
        other = self.adapter(path="/other")
        with (
            patch.object(self.provider, "intent", side_effect=other.intent),
            self.assertRaises(OperationError),
        ):
            self.client.execute(KEY, PAYLOAD)
        self.assertIsNone(self.client.find(KEY))
        self.assertEqual(self.calls, 0)

    def test_bounded_recovery_never_replays(self):
        self.status = 503
        ids = {self.client.execute(key, PAYLOAD).operation_id for key in ("a", "b")}
        (first,) = self.client.process_due()
        self.assertEqual(first.state, State.MANUAL_REVIEW)
        second = self.client.recover((ids - {first.operation_id}).pop())
        self.assertEqual(second.state, State.MANUAL_REVIEW)
        self.assertEqual(self.client.process_due(), ())
        self.assertEqual(self.calls, 2)

    def test_retry_needs_fresh_inputs_and_an_explicit_dispatch(self):
        oid = self.held().operation_id
        plan = self.client.schedule_retry(oid)
        self.assertEqual(plan.state, State.RETRY_SCHEDULED)
        with self.assertRaises(OperationError):
            self.client.dispatch_scheduled(oid, Inputs(PAYLOAD))
        self.now += timedelta(seconds=30)
        self.client.process_due()
        self.status = 201
        for value in (None, Inputs({"order": 12})):
            with self.assertRaises(OperationError):
                self.client.dispatch_scheduled(oid, lambda _, data=value: data)
        self.assertEqual(self.calls, 1)
        done = self.client.dispatch_scheduled(oid, lambda _: Inputs(PAYLOAD))
        self.assertEqual(done.state, State.SUCCEEDED)
        self.assertEqual(self.calls, 2)

    def cancel(self, client, state, **options):
        params = {"revision": state.revision, "actor_id": ACTOR, "reason": CancelReason.WITHDRAWN}
        return client.cancel(state.operation_id, **(params | options))

    def test_cancellation_needs_authorization_and_current_revision(self):
        op = self.held()
        with self.assertRaises(OperationError):
            self.cancel(self.client, op)
        client = self.open_client(authorize_and_record=lambda _: True)
        with self.assertRaises(StaleSnapshot):
            self.cancel(client, op, revision=op.revision + 1)
        for changes in ({"actor_id": UUID(int=0)}, {"reason": "free text"}, {"revision": True}):
            with self.assertRaises(ValidationError):
                self.cancel(client, op, **changes)
        self.assertEqual(client.get(op.operation_id), op)

    def test_uncertainty_cannot_be_cancelled(self):
        audit = MagicMock(return_value=True)
        client = self.open_client(authorize_and_record=audit)
        self.status = 503
        op = client.execute(KEY, PAYLOAD)
        with self.assertRaises(OperationError):
            self.cancel(client, op)
        self.assertEqual(client.get(op.operation_id).effect, Effect.UNRESOLVED)
        audit.assert_not_called()

    def test_authorization_failure_is_sanitized(self):
        op = self.held()
        for gate in (lambda _: 1, MagicMock(side_effect=RuntimeError("sensitive"))):
            with self.assertRaises(OperationError) as caught:
                self.cancel(self.open_client(authorize_and_record=gate), op)
            self.assertNotIn("sensitive", str(caught.exception))
        self.assertEqual(self.client.get(op.operation_id), op)

    def test_approved_cancel_matches_durable_event(self):
        op = self.held()
        log = []

        def record(request):
            log.append(request)
            return True

        result = self.cancel(self.open_client(authorize_and_record=record), op)
        self.assertEqual(result.state, State.CANCELLED)
        (entry,) = log
        self.assertEqual(entry.actor_id, ACTOR)
        self.assertEqual(entry.revision, op.revision)
        self.assertEqual(entry.reason, CancelReason.WITHDRAWN)
        events = self.open_client().history(op.operation_id)
        self.assertEqual(events[-1].kind, EventKind.CANCELLED)
        self.assertEqual(events[-1].occurred_at, entry.requested_at)
        self.assertEqual(self.calls, 1)

    def test_stale_approval_cannot_replace_concurrent_schedule(self):
        op = self.held()

        def competing_update(request):
            self.client.schedule_retry(request.operation_id)
            return True

        with self.assertRaises(StaleSnapshot):
            self.cancel(self.open_client(authorize_and_record=competing_update), op)
        self.assertEqual(self.client.get(op.operation_id).state, State.RETRY_SCHEDULED)

    def test_cli_reports_redacted_state_and_events(self):
        op = self.client.execute(KEY, PAYLOAD)
        SQLiteRecoveryLedger(self.path).suspend()
        for command in ("show", "history"):
            stream = StringIO()
            with redirect_stdout(stream):
                main([command, str(self.path), str(op.operation_id)])
            raw = stream.getvalue()
            view = json.loads(raw)
            self.assertEqual(view["state"], "SUCCEEDED")
            self.assertTrue(view["suspended"])
            self.assertEqual("events" in view, command == "history")
            for private in (KEY, PAYLOAD["order"], "1729", "offline-test-only", str(self.path)):
                self.assertNotIn(private, raw.replace(str(op.operation_id), ""))
        self.assertEqual(self.client.get(op.operation_id), op)
        self.assertEqual(self.calls, 1)

    def test_cli_errors_do_not_echo_inputs_or_create_files(self):
        absent = self.path.with_name("private-file.sqlite")
        bad = self.path.with_name("broken.sqlite")
        bad.write_bytes(b"not sqlite")
        for args, code in (
            (["show", str(absent), str(uuid4())], 1),
            (["history", str(self.path), str(uuid4())], 1),
            (["show", str(bad), str(uuid4())], 1),
            (["show", str(self.path), "sensitive"], 1),
            (["execute", "sensitive"], 2),
        ):
            err = StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as error:
                main(args)
            self.assertEqual(error.exception.code, code)
            self.assertNotIn("private-file", err.getvalue())
            self.assertNotIn("sensitive", err.getvalue())
        self.assertFalse(absent.exists())

    def test_entry_point_import_does_not_run_cli(self):
        stdout, stderr = StringIO(), StringIO()
        with (
            patch("retryledger.cli.commands.main") as command,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            runpy.run_module("retryledger.__main__", run_name="retryledger.__main__")
        command.assert_not_called()
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "")

    def test_module_and_example_show_one_effect(self):
        example = Path(__file__).resolve().parents[3] / "examples/offline_submission.py"
        output = StringIO()
        with patch.object(sys, "argv", ["retryledger", "demo"]), redirect_stdout(output):
            runpy.run_module("retryledger", run_name="__main__")
        result = json.loads(output.getvalue())
        output = StringIO()
        with redirect_stdout(output):
            runpy.run_path(str(example), run_name="__main__")
        self.assertEqual(
            json.loads(output.getvalue()),
            {"writes": 1, "state": "SUCCEEDED", "same_operation": True},
        )
        self.assertEqual(result["initial"], "UNKNOWN")
        self.assertEqual(result["recovered"], "CONFIRMED")
        self.assertEqual((result["writes"], result["lookups"]), (1, 1))

    def test_demo_detects_incorrect_confirmation(self):
        with patch.object(Client, "reconcile", Client.get), self.assertRaises(OperationError):
            run_demo()

    def test_faulting_scope_never_creates_a_ledger(self):
        path = self.path.with_name("unopened.sqlite")
        with (
            patch.object(self.provider, "lookup_scope", side_effect=RuntimeError("sensitive")),
            self.assertRaises(OperationError) as caught,
        ):
            Client(Settings(path=path), self.provider, create=True)
        self.assertFalse(path.exists())
        self.assertNotIn("sensitive", str(caught.exception))

    def test_cli_next_action(self):
        result = self.held()
        plan = self.client.schedule_retry(result.operation_id)
        stream = StringIO()
        with redirect_stdout(stream):
            main(["show", str(self.path), str(result.operation_id)])
        self.assertEqual(
            json.loads(stream.getvalue())["next_action_at"], plan.next_action_at.isoformat()
        )

    def test_optional_typer_isolated(self):
        if find_spec("typer") is not None:
            out = StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit) as success:
                main(["--typer", "demo"])
            self.assertEqual(success.exception.code, 0)
            self.assertEqual(json.loads(out.getvalue())["writes"], 1)
        err = StringIO()
        with (
            patch("retryledger.cli.commands.import_module", side_effect=ImportError),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as error,
        ):
            main(["--typer", "demo"])
        self.assertEqual(error.exception.code, 2)
        module = MagicMock()
        routes = {}

        def register(name):
            def bind(func):
                routes[name] = func

            return bind

        module.Typer.return_value.command.side_effect = register
        with patch("retryledger.cli.commands.import_module", return_value=module):
            main(["--typer", "demo"])
        self.assertEqual(set(routes), {"show", "history", "demo"})
        done = self.client.execute(KEY, PAYLOAD)
        with redirect_stdout(StringIO()):
            routes["show"](str(self.path), str(done.operation_id))
            routes["history"](str(self.path), str(done.operation_id))
            routes["demo"]()
