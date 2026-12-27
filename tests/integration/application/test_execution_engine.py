"""Offline execution contracts with real temporary files and a stateful fake CRM."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from retryledger.application.execution import ExecutionEngine, OutcomeUncommitted
from retryledger.domain.claims import ClaimKind
from retryledger.domain.errors import OperationConflict, OperationError, ValidationError
from retryledger.domain.evidence import (
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.operation import ProviderReference
from retryledger.domain.retry import RetryCheck, RetryPolicy
from retryledger.infrastructure.storage.sqlite import SQLiteLedger
from retryledger.ports.provider import Assessment, Capabilities, Inputs, Reply
from retryledger.ports.storage import Action, Finish, Start, StorageUnavailable

NOW = datetime(2026, 12, 25, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
MARKER = "private-business-value-792"
KEY = OperationKey("sdk", "crm", "sandbox", "customer-19")
ROUTE = Capabilities(provider="crm", account="sandbox", operation_type="create", target="contacts")


def inputs():
    return Inputs({"name": MARKER, "units": [1, 2]}, {"test": True})


def intent(data=None, key=KEY):
    data = data or inputs()
    return OperationIntent(
        key=key,
        operation_type="create",
        target="contacts",
        payload=data.payload,
        parameters=data.parameters,
    )


def evidence(binding, now, observation, source=EvidenceSource.RECEIPT):
    return OutcomeEvidence(
        binding=binding,
        source=source,
        observation=observation,
        observed_at=now,
        expires_at=now + 10 * MINUTE,
    )


class FakeCRM:
    def __init__(self):
        self.now = NOW
        self.route = ROUTE
        self.calls = []
        self.checks = []
        self.records = []
        self.allow = True
        self.arrival = timedelta(seconds=5)
        self.response = self.create

    def capabilities(self):
        return self.route

    def assess(self, op):
        self.checks.append(op.state)
        check = RetryCheck(
            binding=op.retry_binding(),
            checked_at=self.now,
            valid_until=self.now + 5 * MINUTE,
            retained_until=self.now + 2 * MINUTE,
            retry_permitted=self.allow,
            in_flight_safe=True,
        )
        return Assessment(check, self.now + self.arrival if self.arrival else None)

    def execute(self, request):
        self.calls.append(request)
        return self.response(request)

    def create(self, request):
        self.records.append(json.loads(request.payload_json))
        return Reply(
            status=201,
            proof=evidence(request.binding, self.now, Observation.COMPLETION),
            reference=ProviderReference(binding=request.binding, value="crm_01"),
        )

    def rejected(self, request):
        return Reply(
            status=429,
            proof=evidence(request.binding, self.now, Observation.NONEXECUTION),
            retry_after="45",
        )


class EngineTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "engine.db"
        self.crm = FakeCRM()
        self.ledger = SQLiteLedger(self.path, create=True, clock=self.clock)
        self.engine = self.worker(self.ledger)

    def clock(self):
        return self.crm.now

    def worker(self, ledger):
        return ExecutionEngine(ledger, self.crm, worker_id=uuid4(), clock=self.clock)

    def reopen(self):
        return SQLiteLedger(self.path, clock=self.clock, timeout_ms=10000)

    def test_durable_before_call_and_no_open_writer(self):
        observed = []

        def inspect(request):
            with closing(sqlite3.connect(self.path, timeout=0)) as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.rollback()
            observed.append(self.reopen().get(request.binding.operation_id))
            return self.crm.create(request)

        self.crm.response = inspect
        result = self.engine.execute(intent(), inputs())
        self.assertEqual(result.state, State.SUCCEEDED)
        self.assertEqual(result.reference.value, "crm_01")
        request = self.crm.calls[0]
        self.assertEqual(observed[0].binding(), request.binding)
        self.assertEqual(observed[0].state, State.EXECUTING)
        self.assertEqual(request.route, ROUTE)
        self.assertEqual(json.loads(request.parameters_json), {"test": True})
        self.assertEqual(request.lease_expires_at, NOW + 2 * MINUTE)
        self.assertEqual(self.reopen().find(KEY).result, result)
        self.assertNotIn(MARKER, repr(request) + repr(inputs()) + repr(result))
        for path in self.path.parent.iterdir():
            self.assertNotIn(MARKER.encode(), path.read_bytes())

    def test_terminal_duplicate_and_conflicting_payload(self):
        result = self.engine.execute(intent(), inputs())
        duplicate = self.engine.execute(intent(), lambda _: None)
        self.assertEqual(result, duplicate)
        with self.assertRaises(OperationConflict):
            self.engine.execute(intent(Inputs(None)), Inputs(None))
        self.assertEqual(len(self.crm.calls), 1)
        self.assertEqual(len(self.ledger.submissions(result.operation_id)), 3)

    def test_lost_response_after_external_effect_and_restart(self):
        def lose(request):
            self.crm.create(request)
            raise TimeoutError(MARKER)

        self.crm.response = lose
        result = self.engine.execute(intent(), inputs())
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertEqual(result.effect, Effect.UNRESOLVED)
        reopened = self.worker(self.reopen())
        self.assertEqual(reopened.execute(intent(), inputs()), result)
        with self.assertRaises(OperationError):
            reopened.schedule_retry(result.operation_id)
        with self.assertRaises(OperationError):
            reopened.dispatch_scheduled(result.operation_id, inputs())
        self.assertEqual(self.crm.records, [inputs().payload])
        self.assertNotIn(MARKER.encode(), self.path.read_bytes())

    def test_missing_or_incorrect_resolution_keeps_pending(self):
        def unavailable(_):
            raise RuntimeError(MARKER)

        for source in (unavailable, lambda _: None, Inputs(None), Inputs(inputs().payload)):
            with self.assertRaises(OperationError) as error:
                self.engine.execute(intent(), source)
            self.assertNotIn(MARKER, str(error.exception))
        pending = self.ledger.find(KEY)
        self.assertEqual(pending.state, State.PENDING)
        self.assertFalse(pending.attempts)
        self.assertFalse(self.crm.calls)
        result = self.worker(self.reopen()).execute(intent(), lambda _: inputs())
        self.assertEqual(result.operation_id, pending.operation_id)
        self.assertEqual(result.state, State.SUCCEEDED)

    def test_payload_snapshot_is_detached_from_caller(self):
        values = inputs()

        def change():
            values.payload["units"].append(3)
            values.parameters.clear()
            return ROUTE

        with patch.object(self.crm, "capabilities", side_effect=change):
            result = self.engine.execute(intent(), values)
        self.assertEqual(result.state, State.SUCCEEDED)
        self.assertEqual(self.crm.records, [inputs().payload])
        self.assertEqual(json.loads(self.crm.calls[0].parameters_json), inputs().parameters)

    def test_invalid_configuration_and_missing_operation(self):
        with self.assertRaises(ValidationError):
            ExecutionEngine(self.ledger, self.crm, worker_id=uuid4(), lease=timedelta(0))
        with self.assertRaises(OperationError):
            self.engine.schedule_retry(uuid4())
        with self.assertRaises(ValidationError):
            self.engine.execute(intent(), Inputs({"authorization": MARKER}))
        self.assertFalse(self.crm.calls)

    def test_route_rechecked_and_must_match(self):
        for field in ("account", "provider", "operation_type", "target"):
            self.crm.route = replace(ROUTE, **{field: "elsewhere"})
            with self.assertRaises(OperationError):
                self.engine.execute(intent(), inputs())
        with (
            patch.object(self.crm, "capabilities", side_effect=RuntimeError(MARKER)),
            self.assertRaises(OperationError) as error,
        ):
            self.engine.execute(intent(), inputs())
        self.assertNotIn(MARKER, str(error.exception))
        self.assertFalse(self.ledger.find(KEY).attempts)
        with (
            patch.object(self.crm, "capabilities", side_effect=[ROUTE, self.crm.route]),
            self.assertRaises(OperationError),
        ):
            self.engine.execute(intent(), inputs())
        self.assertEqual(self.ledger.find(KEY).state, State.EXECUTING)
        self.assertFalse(self.crm.calls)

    def test_failed_pre_dispatch_guard_never_sends(self):
        with (
            patch.object(self.ledger, "require_dispatch", side_effect=StorageUnavailable()),
            self.assertRaises(StorageUnavailable),
        ):
            self.engine.execute(intent(), inputs())
        self.assertEqual(self.engine.execute(intent(), inputs()).state, State.EXECUTING)
        self.assertFalse(self.crm.calls)

    def test_claim_write_failure_and_wrong_returned_owner(self):
        with (
            patch.object(self.ledger, "apply", side_effect=StorageUnavailable()),
            self.assertRaises(StorageUnavailable),
        ):
            self.engine.execute(intent(), inputs())
        pending = self.ledger.find(KEY)
        with (
            patch.object(self.ledger, "apply", return_value=pending),
            self.assertRaises(OperationError),
        ):
            self.engine.execute(intent(), inputs())
        self.assertFalse(self.crm.calls)

    def test_storage_failure_after_write(self):
        def suspend(request):
            response = self.crm.create(request)
            self.ledger.suspend()
            return response

        self.crm.response = suspend
        with self.assertRaises(OutcomeUncommitted) as error:
            self.engine.execute(intent(), inputs())
        self.assertEqual(error.exception.operation_id, self.crm.calls[0].binding.operation_id)
        self.assertEqual(len(self.crm.records), 1)

    def test_disk_full_before_dispatch_and_after_external_success(self):
        self.check_full("dispatch")
        self.check_full("outcome")

    def check_full(self, phase):
        connect = sqlite3.connect
        path = self.path.with_suffix("." + phase)
        ledger = SQLiteLedger(path, create=True, clock=self.clock)
        worker = self.worker(ledger)
        commits = []

        class Limited(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql == "COMMIT" and not self.execute("PRAGMA query_only").fetchone()[0]:
                    commits.append(sql)
                    if len(commits) == limit:
                        error = sqlite3.OperationalError()
                        error.sqlite_errorcode = sqlite3.SQLITE_FULL
                        raise error
                return super().execute(sql, *args, **kwargs)

        limit = 3 if phase == "dispatch" else 4
        failure = StorageUnavailable if phase == "dispatch" else OutcomeUncommitted

        def limited(*args, **kwargs):
            return connect(*args, **kwargs, factory=Limited)

        with patch.object(sqlite3, "connect", limited), self.assertRaises(failure):
            worker.execute(intent(), inputs())
        peer = SQLiteLedger(path, clock=self.clock)
        live = peer.find(KEY)
        self.assertIs(live.state, State.EXECUTING)
        with self.assertRaises(StorageUnavailable):
            self.worker(peer).execute(intent(), inputs())
        peer.resume_after_storage_check(peer.storage_incident())
        self.crm.now += 3 * MINUTE
        expired = peer.apply(live, Action.EXPIRE)
        self.assertIs(expired.state, State.UNKNOWN)
        self.assertIs(expired.effect, Effect.UNRESOLVED)
        self.assertEqual(worker.execute(intent(), inputs()), expired.result)
        self.assertEqual(len(self.crm.calls), int(phase == "outcome"))
        self.assertEqual(len(self.crm.records), int(phase == "outcome"))

    def test_commit_acknowledgement_lost(self):
        apply = self.ledger.apply

        def lost(op, change):
            updated = apply(op, change)
            if isinstance(change, Finish):
                raise StorageUnavailable(MARKER)
            return updated

        with (
            patch.object(self.ledger, "apply", side_effect=lost),
            self.assertRaises(OutcomeUncommitted) as error,
        ):
            self.engine.execute(intent(), inputs())
        self.assertNotIn(MARKER, str(error.exception))
        self.assertEqual(
            self.worker(self.reopen()).execute(intent(), inputs()).state, State.SUCCEEDED
        )
        self.assertEqual(len(self.crm.calls), 1)

    def test_worker_loses_lease_during_send(self):
        def delay(request):
            response = self.crm.create(request)
            self.crm.now = request.lease_expires_at
            self.ledger.apply(self.ledger.find(KEY), Action.EXPIRE)
            return response

        self.crm.response = delay
        with self.assertRaises(OutcomeUncommitted):
            self.engine.execute(intent(), inputs())
        self.assertEqual(self.engine.execute(intent(), inputs()).state, State.UNKNOWN)
        self.assertEqual(len(self.crm.records), 1)

    def test_ten_competing_submissions(self):
        barrier = Barrier(10, timeout=30)

        def resolve(_):
            barrier.wait()
            return inputs()

        def submit(_):
            return self.worker(self.reopen()).execute(intent(), resolve)

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(submit, range(10)))
        self.assertEqual(len({r.operation_id for r in results}), 1)
        self.assertEqual(len(self.crm.calls), 1)
        self.assertEqual(len(self.crm.records), 1)
        self.assertEqual(self.ledger.find(KEY).state, State.SUCCEEDED)

    def test_status_alone_never_authorizes(self):
        for status in (200, 202, 401, 403, 429, 500, 503, None):
            self.crm.response = lambda _, code=status: Reply(status=code)
            key = replace(KEY, idempotency_key=str(status))
            result = self.engine.execute(intent(key=key), inputs())
            self.assertEqual(result.state, State.UNKNOWN)

    def test_reject_contradictory_or_untrusted_receipts(self):
        def malformed(request):
            good = self.crm.create(request)
            proof = good.proof
            foreign = replace(proof.binding, attempt_id=uuid4())
            return (
                object(),
                replace(good, status=202),
                replace(good, status=500),
                replace(good, status="200"),
                replace(good, status=None),
                replace(good, proof=replace(proof, binding=foreign)),
                replace(good, proof=replace(proof, source=EvidenceSource.INDIRECT_SEARCH)),
                replace(good, proof=replace(proof, observed_at=NOW - MINUTE)),
                replace(good, proof=replace(proof, observed_at=NOW + MINUTE)),
                replace(good, proof=replace(proof, observation=Observation.INCONCLUSIVE)),
                replace(good, reference=replace(good.reference, binding=foreign)),
                replace(self.crm.rejected(request), status=500),
                replace(self.crm.rejected(request), reference=good.reference),
            )[index]

        self.crm.response = malformed
        for index in range(13):
            key = replace(KEY, idempotency_key=str(index))
            result = self.engine.execute(intent(key=key), inputs())
            self.assertEqual(result.state, State.UNKNOWN)
            self.assertIsNone(result.reference)

    def test_partial_conflict_invalid_delay_and_exhausted_uncertainty(self):
        for observation in (Observation.PARTIAL, Observation.CONFLICTING):
            self.crm.response = lambda r, obs=observation: Reply(
                status=207, proof=evidence(r.binding, NOW, obs)
            )
            key = replace(KEY, idempotency_key=observation.name)
            self.assertEqual(
                self.engine.execute(intent(key=key), inputs()).state, State.MANUAL_REVIEW
            )
        self.crm.response = lambda _: Reply(status=429, retry_after="bad")
        self.assertEqual(self.engine.execute(intent(), inputs()).state, State.MANUAL_REVIEW)
        self.crm.response = lambda _: Reply(status=202)
        result = self.engine.execute(
            intent(key=replace(KEY, idempotency_key="last")),
            inputs(),
            policy=RetryPolicy(max_attempts=1),
        )
        self.assertEqual(result.state, State.MANUAL_REVIEW)

    def test_verified_pretransmission_failure(self):
        self.crm.response = lambda r: replace(self.crm.rejected(r), status=None)
        result = self.engine.execute(intent(), inputs(), policy=RetryPolicy(max_attempts=1))
        self.assertEqual(result.state, State.FAILED)
        self.assertEqual(result.effect, Effect.VERIFIED_NO_EFFECT)

    def test_retry_floor_restart_and_fresh_binding_at_each_step(self):
        self.crm.response = self.crm.rejected
        result = self.engine.execute(intent(), inputs())
        self.assertEqual(result.state, State.RETRYABLE)
        scheduled = self.engine.schedule_retry(result.operation_id)
        self.assertEqual(scheduled.next_action_at, NOW + timedelta(seconds=45))
        self.assertEqual(self.engine.execute(intent(), inputs()), scheduled)
        worker = self.worker(self.reopen())
        with self.assertRaises(OperationError):
            worker.dispatch_scheduled(result.operation_id, inputs())
        self.crm.now = scheduled.next_action_at
        with self.assertRaises(OperationError):
            worker.dispatch_scheduled(result.operation_id, Inputs(None))
        self.assertEqual(len(self.crm.calls), 1)
        self.crm.response = self.crm.create
        result = worker.dispatch_scheduled(result.operation_id, inputs())
        self.assertEqual(result.state, State.SUCCEEDED)
        self.assertEqual(result.attempt_count, 2)
        self.assertEqual(
            self.crm.checks,
            [State.RETRYABLE, State.RETRY_SCHEDULED, State.RETRY_SCHEDULED, State.EXECUTING],
        )
        first, second = self.crm.calls
        self.assertNotEqual(first.binding.attempt_id, second.binding.attempt_id)
        self.assertEqual(first.binding.identity, second.binding.identity)

    def test_assessment_failure_and_revocation(self):
        self.crm.response = self.crm.rejected
        oid = self.engine.execute(intent(), inputs()).operation_id
        with (
            patch.object(self.crm, "assess", side_effect=RuntimeError(MARKER)),
            self.assertRaises(OperationError) as error,
        ):
            self.engine.schedule_retry(oid)
        self.assertNotIn(MARKER, str(error.exception))
        with (
            patch.object(self.crm, "assess", return_value=None),
            self.assertRaises(OperationError),
        ):
            self.engine.schedule_retry(oid)
        self.crm.now = self.engine.schedule_retry(oid).next_action_at
        assess = self.crm.assess

        def revoke(op):
            self.crm.allow = op.state is not State.EXECUTING
            return assess(op)

        with (
            patch.object(self.crm, "assess", side_effect=revoke),
            self.assertRaises(OperationError),
        ):
            self.engine.dispatch_scheduled(oid, inputs())
        self.assertEqual(len(self.crm.calls), 1)

    def protected(self):
        self.crm.response = lambda _: Reply(status=202)
        result = self.engine.execute(
            intent(), inputs(), policy=RetryPolicy(allow_protected_replay=True)
        )
        lookup = self.ledger.apply(
            self.ledger.get(result.operation_id),
            Start(
                kind=ClaimKind.RECONCILIATION,
                claim_id=uuid4(),
                attempt_id=uuid4(),
                worker_id=uuid4(),
                expires_at=NOW + MINUTE,
            ),
        )
        proof = evidence(
            lookup.binding(), NOW, Observation.REPLAY_PROTECTION, EvidenceSource.IDEMPOTENCY_RECORD
        )
        self.ledger.apply(lookup, Finish(claim=lookup.claim, proof=proof))
        with self.assertRaises(OperationError):
            self.engine.schedule_retry(result.operation_id)
        self.crm.route = replace(ROUTE, protected_replay=True)
        self.crm.response = self.crm.create
        self.crm.now = self.engine.schedule_retry(result.operation_id).next_action_at
        return result.operation_id

    def test_retention_boundary_blocks_send(self):
        oid = self.protected()
        self.crm.arrival = 2 * MINUTE
        with self.assertRaises(OperationError):
            self.engine.dispatch_scheduled(oid, inputs())
        self.assertEqual(len(self.crm.calls), 1)

    def test_protected_replay_cannot_settle_prior_uncertainty(self):
        oid = self.protected()
        result = self.engine.dispatch_scheduled(oid, inputs())
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertEqual(result.effect, Effect.UNRESOLVED)
        self.assertIsNone(result.reference)
        self.assertEqual(len(self.crm.calls), 2)
        self.assertEqual(self.crm.calls[-1].arrival_deadline, self.crm.now + timedelta(seconds=5))

    def test_lease_expires_as_ledger_returns(self):
        original = self.ledger.require_dispatch

        def slow(*args, **kwargs):
            original(*args, **kwargs)
            self.crm.now += 2 * MINUTE

        with (
            patch.object(self.ledger, "require_dispatch", side_effect=slow),
            self.assertRaises(OperationError),
        ):
            self.engine.execute(intent(), inputs())
        self.assertFalse(self.crm.calls)
        self.assertEqual(self.ledger.find(KEY).state, State.EXECUTING)

    def test_default_utc_and_raw_malformed_reply(self):
        ledger = SQLiteLedger(self.path)
        worker = ExecutionEngine(ledger, self.crm, worker_id=uuid4())
        self.crm.response = lambda _: object()
        result = worker.execute(intent(), inputs())
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertEqual(result.updated_at.tzinfo, UTC)

    def test_stale_worker_returns_current_snapshot(self):
        competing = self.worker(self.reopen())

        def resolve(_):
            competing.execute(intent(), inputs())
            return inputs()

        result = self.engine.execute(intent(), resolve)
        self.assertEqual(result.state, State.SUCCEEDED)
        self.assertEqual(result, self.ledger.find(KEY).result)
        self.assertEqual(len(self.crm.calls), 1)

    def test_interrupt_after_effect_prevents_resubmission(self):
        def interrupt(request):
            self.crm.create(request)
            raise KeyboardInterrupt

        self.crm.response = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.engine.execute(intent(), inputs())
        resumed = self.worker(self.reopen()).execute(intent(), inputs())
        self.assertEqual(resumed.state, State.EXECUTING)
        self.crm.now += 3 * MINUTE
        expired = self.ledger.apply(self.ledger.find(KEY), Action.EXPIRE)
        self.assertEqual(expired.state, State.UNKNOWN)
        self.assertEqual(self.engine.execute(intent(), inputs()), expired.result)
        self.assertEqual(len(self.crm.records), 1)

    def test_scheduled_workers_compete_for_one_new_attempt(self):
        self.crm.response = self.crm.rejected
        oid = self.engine.execute(intent(), inputs()).operation_id
        self.crm.now = self.engine.schedule_retry(oid).next_action_at
        self.crm.response = self.crm.create
        gate = Barrier(10, timeout=30)

        def resolve(_):
            gate.wait()
            return inputs()

        def dispatch(_):
            return self.worker(self.reopen()).dispatch_scheduled(oid, resolve)

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(dispatch, range(10)))
        self.assertEqual({r.attempt_count for r in results}, {2})
        self.assertEqual(len(self.crm.calls), 2)
        self.assertEqual(len(self.crm.records), 1)
        self.assertEqual(self.ledger.get(oid).state, State.SUCCEEDED)
