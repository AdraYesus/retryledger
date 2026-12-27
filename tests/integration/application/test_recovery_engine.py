"""Disposable restart, evidence, fencing and contention tests. No network."""

import os
import sqlite3
import subprocess
import sys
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

from retryledger.application.execution import ExecutionEngine
from retryledger.application.recovery import (
    ReconciliationError,
    RecoveryEngine,
    RecoveryUncommitted,
)
from retryledger.domain.claims import ClaimKind
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import (
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.operation import Operation, ProviderReference
from retryledger.domain.records import EventKind, ReconciliationOutcome
from retryledger.domain.retry import RetryCheck, RetryPolicy
from retryledger.infrastructure.storage.recovery import SQLiteRecoveryLedger
from retryledger.ports.provider import Assessment, Capabilities, Inputs
from retryledger.ports.reconciliation import LookupReply, LookupScope
from retryledger.ports.storage import (
    Finish,
    StaleSnapshot,
    Start,
    StorageIntegrityError,
    StorageUnavailable,
)

NOW = datetime(2026, 12, 25, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
SECOND = timedelta(seconds=1)
KEY = OperationKey("shop", "crm", "north", "order-101")
ROUTE = Capabilities(
    provider="crm", account="north", operation_type="create", target="orders", protected_replay=True
)
SCOPE = LookupScope(namespace="shop", route=ROUTE, supported=True)
PRIVATE = "private-test-marker-2851"


def intent(key=KEY):
    return OperationIntent(
        key=key,
        operation_type="create",
        target="orders",
        payload={"note": PRIVATE},
        parameters={},
    )


def start(kind, now):
    return Start(
        kind=kind,
        worker_id=uuid4(),
        attempt_id=uuid4(),
        claim_id=uuid4(),
        expires_at=now + MINUTE,
    )


class CRM:
    """The fake external service keeps its own durable, append-only record file."""

    def __init__(self, path):
        self.records = path.with_suffix(".records")
        self.now = NOW
        self.scope = SCOPE
        self.calls = []
        self.mode = "timeout"
        self.handler = self.find
        self.allow = True

    def clock(self):
        return self.now

    def capabilities(self):
        return self.scope.route

    def lookup_scope(self):
        return self.scope

    def assess(self, op):
        return Assessment(
            RetryCheck(
                binding=op.retry_binding(),
                checked_at=self.now,
                valid_until=self.now + 3 * MINUTE,
                retained_until=self.now + 3 * MINUTE,
                retry_permitted=self.allow,
                in_flight_safe=True,
            ),
            self.now + SECOND,
        )

    def execute(self, request):
        with self.records.open("a", encoding="ascii") as stream:
            stream.write(request.binding.identity.digest + "\n")
        if self.mode == "crash":
            os._exit(72)
        raise TimeoutError(PRIVATE)

    def reconcile(self, request):
        self.calls.append(request)
        return self.handler(request)

    def reply(self, request, source, observation, *, complete=True, delay=None):
        proof = OutcomeEvidence(
            binding=request.binding,
            observed_at=self.now,
            expires_at=self.now + 10 * MINUTE,
            source=source,
            observation=observation,
        )
        return LookupReply(proof=proof, covers_all_attempts=complete, retry_after=delay)

    def find(self, request):
        rows = self.records.read_text(encoding="ascii").splitlines()
        count = rows.count(request.binding.identity.digest)
        if count == 0:
            return self.weak(request)
        if count > 1:
            return self.reply(request, EvidenceSource.MATCHED_EFFECT, Observation.CONFLICTING)
        reply = self.reply(request, EvidenceSource.MATCHED_EFFECT, Observation.COMPLETION)
        return replace(
            reply, reference=ProviderReference(binding=request.binding, value="order101")
        )

    def weak(self, request):
        return self.reply(
            request, EvidenceSource.INDIRECT_SEARCH, Observation.NONEXECUTION, complete=False
        )

    def negative(self, request):
        return self.reply(request, EvidenceSource.RECEIPT, Observation.NONEXECUTION, delay="45")

    def protected(self, request):
        return self.reply(request, EvidenceSource.IDEMPOTENCY_RECORD, Observation.REPLAY_PROTECTION)


def submit(ledger, crm):
    worker = ExecutionEngine(ledger, crm, worker_id=uuid4(), clock=crm.clock)
    return worker.execute(intent(), Inputs({"note": PRIVATE}))


def child(path, mode):
    crm = CRM(path)
    crm.mode = mode
    ledger = SQLiteRecoveryLedger(path, clock=crm.clock)
    result = submit(ledger, crm)
    if result.state is not State.UNKNOWN:
        raise RuntimeError("Expected lost response")


class RecoveryTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.db"
        self.crm = CRM(self.path)
        self.db = SQLiteRecoveryLedger(self.path, create=True, clock=self.crm.clock)
        self.worker = self.engine(self.db)

    def reopen(self):
        return SQLiteRecoveryLedger(self.path, clock=self.crm.clock, timeout_ms=10000)

    def engine(self, db):
        return RecoveryEngine(
            db, self.crm, worker_id=uuid4(), scope=self.crm.scope, clock=self.crm.clock
        )

    def pending(self, key=KEY, **kwargs):
        candidate = Operation(
            operation_id=uuid4(),
            correlation_id=uuid4(),
            intent=intent(key),
            registered_at=self.crm.now,
            policy=RetryPolicy(**kwargs),
        )
        return self.db.register(candidate).operation

    def unknown(self, key=KEY, delay=None, **kwargs):
        op = self.pending(key, **kwargs)
        run = self.db.apply(op, start(ClaimKind.EXECUTION, self.crm.now))
        return self.db.apply(run, Finish(claim=run.claim, retry_after=delay))

    def writer(self):
        return ExecutionEngine(self.db, self.crm, worker_id=uuid4(), clock=self.crm.clock)

    def launch(self, mode):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path("src").resolve())
        process = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), str(self.path), mode],
            env=env,
            timeout=30,
            check=False,
        )
        self.assertEqual(process.returncode, 72 if mode == "crash" else 0)
        self.assertEqual(len(self.crm.records.read_text(encoding="ascii").splitlines()), 1)
        return self.reopen().find(KEY)

    def test_lost_response_across_process_restart(self):
        op = self.launch("timeout")
        self.assertEqual(op.state, State.UNKNOWN)
        reopened = self.reopen()
        worker = self.engine(reopened)
        (result,) = worker.process_due()
        self.assertEqual(result.state, State.CONFIRMED)
        self.assertEqual(result.effect, Effect.VERIFIED_COMPLETION)
        self.assertEqual(result.reference.value, "order101")
        self.assertEqual(result.attempt_count, 1)
        self.assertEqual(result.reconciliation_count, 1)
        self.assertEqual(worker.process_due(), ())
        self.assertEqual(worker.reconcile(op.operation_id), result)
        self.assertEqual(submit(self.reopen(), self.crm), result)
        self.assertEqual(len(self.crm.calls), 1)
        self.assertEqual(
            self.crm.records.read_text(encoding="ascii").splitlines(), [op.intent.identity.digest]
        )
        self.assertNotIn(PRIVATE.encode(), self.path.read_bytes())
        stored = self.db.get(op.operation_id)
        self.assertEqual(stored.events[-1].kind, EventKind.RECONCILIATION_COMPLETED)
        self.assertEqual(stored.reconciliations[0].outcome, ReconciliationOutcome.MATCHED)

    def test_crash_between_external_success_and_local_finish(self):
        run = self.launch("crash")
        self.assertEqual(run.state, State.EXECUTING)
        worker = self.engine(self.reopen())
        self.assertEqual(worker.recover(run.operation_id), run.result)
        self.assertEqual(worker.process_due(), ())
        self.crm.now = run.claim.expires_at
        (expired,) = worker.process_due()
        self.assertEqual(expired.state, State.UNKNOWN)
        self.assertFalse(self.crm.calls)
        with self.assertRaises(StaleSnapshot):
            self.db.apply(run, Finish(claim=run.claim))
        (settled,) = worker.process_due()
        self.assertEqual(settled.state, State.CONFIRMED)
        self.assertEqual(len(self.crm.records.read_text(encoding="ascii").splitlines()), 1)
        self.assertEqual(self.crm.calls[0].execution_ids, (run.attempts[0].attempt_id,))

    def test_read_after_claim_commit_and_no_open_writer(self):
        op = self.unknown()
        observations = []

        def check(request):
            with closing(sqlite3.connect(self.path, timeout=0)) as db:
                db.execute("BEGIN IMMEDIATE")
                db.rollback()
            observations.append(self.reopen().get(op.operation_id))
            return self.crm.weak(request)

        self.crm.handler = check
        self.worker.reconcile(op.operation_id)
        (current,) = observations
        (request,) = self.crm.calls
        self.assertEqual(request.binding, current.binding())
        self.assertEqual(request.lookup_id, current.reconciliations[0].attempt_id)
        self.assertEqual(request.lease_expires_at, current.claim.expires_at)
        self.assertEqual(current.claim.fence, 2)
        self.assertIsNone(request.binding.attempt_id)

    def test_expired_lookup_preserves_uncertainty_and_budget(self):
        op = self.unknown(max_reconciliations=2)
        lookup = self.db.apply(op, start(ClaimKind.RECONCILIATION, NOW))
        self.crm.now += MINUTE
        expired = self.worker.recover(op.operation_id)
        self.assertEqual(expired.state, State.UNKNOWN)
        self.assertFalse(self.crm.calls)
        self.crm.handler = self.crm.weak
        result = self.worker.reconcile(op.operation_id)
        self.assertEqual(result.state, State.MANUAL_REVIEW)
        self.assertEqual(result.effect, Effect.UNRESOLVED)
        self.assertEqual(result.reconciliation_count, 2)
        with self.assertRaises(StaleSnapshot):
            self.db.apply(lookup, Finish(claim=lookup.claim))
        self.assertEqual(self.worker.process_due(), ())

    def test_expiry_of_last_lookup_goes_to_review(self):
        op = self.unknown(max_reconciliations=1)
        self.db.apply(op, start(ClaimKind.RECONCILIATION, NOW))
        self.crm.now += MINUTE
        (result,) = self.worker.process_due()
        self.assertEqual(result.state, State.MANUAL_REVIEW)
        self.assertFalse(self.crm.calls)

    def test_lookup_floor_survives_restart_and_clock_regression(self):
        op = self.unknown(delay="10")
        self.assertEqual(self.worker.reconcile(op.operation_id), op.result)
        self.crm.handler = lambda r: replace(self.crm.weak(r), retry_after="90")
        self.crm.now += 10 * SECOND
        result = self.worker.reconcile(op.operation_id)
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertEqual(result.next_action_at, NOW + 100 * SECOND)
        self.crm.now = NOW
        worker = self.engine(self.reopen())
        self.assertEqual(worker.recover(op.operation_id), result)
        self.assertEqual(worker.process_due(), ())
        self.assertEqual(len(self.crm.calls), 1)
        self.crm.now = result.next_action_at
        self.assertEqual(worker.process_due()[0].reconciliation_count, 2)

    def test_weak_evidence_never_authorizes_replay(self):
        op = self.unknown()
        self.crm.handler = self.crm.weak
        for count in range(1, 6):
            (result,) = self.worker.process_due()
            self.assertEqual(result.reconciliation_count, count)
            self.assertEqual(result.effect, Effect.UNRESOLVED)
            with self.assertRaises(OperationError):
                self.writer().schedule_retry(op.operation_id)
            if count < 5:
                self.assertEqual(result.state, State.UNKNOWN)
                self.assertGreater(result.next_action_at, self.crm.now)
                self.assertLessEqual(result.next_action_at, self.crm.now + 2**count * SECOND)
                self.assertEqual(self.worker.process_due(), ())
                self.crm.now = result.next_action_at
        self.assertEqual(result.state, State.MANUAL_REVIEW)
        self.assertFalse(self.crm.records.exists())

    def test_timeout_is_sanitized_and_backed_off(self):
        op = self.unknown()

        def lost(_):
            raise TimeoutError(PRIVATE)

        self.crm.handler = lost
        result = self.worker.recover(op.operation_id)
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertGreater(result.next_action_at, NOW)
        self.assertEqual(self.db.find(KEY).evidence[-1].observation, Observation.INCONCLUSIVE)
        self.assertNotIn(PRIVATE.encode(), self.path.read_bytes())

    def test_authoritative_nonexecution_requires_explicit_retry(self):
        op = self.unknown()
        self.crm.handler = self.crm.negative
        result = self.worker.reconcile(op.operation_id)
        self.assertEqual(result.state, State.RETRYABLE)
        self.assertEqual(result.effect, Effect.VERIFIED_NO_EFFECT)
        self.assertEqual(self.worker.process_due(), ())
        self.assertFalse(self.crm.records.exists())
        plan = self.writer().schedule_retry(op.operation_id)
        self.assertEqual(plan.next_action_at, NOW + 45 * SECOND)
        self.crm.now = plan.next_action_at
        self.assertEqual(self.worker.recover(op.operation_id), plan)
        self.assertEqual(self.worker.process_due(), ())
        self.crm.allow = False
        with self.assertRaises(OperationError):
            self.writer().dispatch_scheduled(op.operation_id, Inputs({"note": PRIVATE}))
        self.assertFalse(self.crm.records.exists())
        self.crm.now = NOW + 3 * MINUTE
        (expired,) = self.worker.process_due()
        self.assertEqual(expired.state, State.MANUAL_REVIEW)

    def test_protected_replay_preserves_unknown_effect(self):
        op = self.unknown(allow_protected_replay=True)
        self.crm.handler = self.crm.protected
        result = self.worker.reconcile(op.operation_id)
        self.assertEqual(result.state, State.RETRYABLE)
        self.assertEqual(result.effect, Effect.UNRESOLVED)
        self.assertFalse(self.crm.records.exists())
        plan = self.writer().schedule_retry(op.operation_id)
        self.crm.now = plan.next_action_at
        self.crm.allow = False
        with self.assertRaises(OperationError):
            self.writer().dispatch_scheduled(op.operation_id, Inputs({"note": PRIVATE}))
        self.assertFalse(self.crm.records.exists())

    def test_provider_and_policy_must_both_allow_protection(self):
        self.crm.handler = self.crm.protected
        denied = self.unknown()
        self.assertEqual(self.worker.reconcile(denied.operation_id).state, State.MANUAL_REVIEW)
        other = self.unknown(replace(KEY, idempotency_key="2"), allow_protected_replay=True)
        self.crm.scope = replace(SCOPE, route=replace(ROUTE, protected_replay=False))
        result = self.engine(self.db).reconcile(other.operation_id)
        self.assertEqual(result.state, State.MANUAL_REVIEW)
        self.assertEqual(result.effect, Effect.UNRESOLVED)

    def test_unsupported_provider_never_contacts_external_service(self):
        self.unknown()
        self.crm.scope = replace(SCOPE, supported=False)
        (result,) = self.engine(self.db).process_due()
        self.assertEqual(result.state, State.MANUAL_REVIEW)
        self.assertFalse(self.crm.calls)

    def test_partial_or_conflicting_and_duplicate_matches(self):
        op = submit(self.db, self.crm)
        self.crm.records.write_bytes(self.crm.records.read_bytes() * 2)
        self.assertEqual(self.worker.reconcile(op.operation_id).state, State.MANUAL_REVIEW)
        second = self.unknown(replace(KEY, idempotency_key="second"))
        self.crm.handler = lambda r: self.crm.reply(
            r, EvidenceSource.MATCHED_EFFECT, Observation.PARTIAL
        )
        self.assertEqual(self.worker.recover(second.operation_id).state, State.MANUAL_REVIEW)
        self.assertEqual(self.db.get(second.operation_id).effect, Effect.UNRESOLVED)

    def test_bad_proofs_cannot_confirm_or_authorize(self):
        def bad(request):
            good = self.crm.negative(request)
            proof = good.proof
            foreign = replace(request.binding, operation_id=uuid4())
            ref = ProviderReference(binding=foreign, value="wrong")
            completion = self.crm.reply(request, EvidenceSource.RECEIPT, Observation.COMPLETION)
            examples = (
                None,
                replace(good, proof=None),
                replace(good, proof=replace(proof, binding=foreign)),
                replace(good, proof=replace(proof, observed_at=NOW - SECOND)),
                replace(good, proof=replace(proof, observed_at=NOW + SECOND)),
                replace(good, covers_all_attempts=False),
                replace(good, reference=ref),
                replace(completion, covers_all_attempts=False),
                replace(completion, reference=ref),
                replace(self.crm.weak(request), retry_after="invalid-delay"),
            )
            return examples[int(request.binding.identity.key.idempotency_key)]

        self.crm.handler = bad
        for index in range(10):
            op = self.unknown(replace(KEY, idempotency_key=str(index)))
            result = self.worker.reconcile(op.operation_id)
            self.assertEqual(result.state, State.MANUAL_REVIEW)
            self.assertEqual(result.effect, Effect.UNRESOLVED)
            self.assertIsNone(result.reference)

    def test_discovery_scopes_and_filters_before_limiting(self):
        self.pending()
        remote = self.unknown(replace(KEY, provider_account="south"))
        self.unknown(replace(KEY, namespace="other"))
        self.crm.now += MINUTE
        local = self.unknown(replace(KEY, idempotency_key="next"))
        self.crm.handler = self.crm.weak
        (result,) = self.worker.process_due(limit=1)
        self.assertEqual(result.operation_id, local.operation_id)
        with self.assertRaises(ReconciliationError):
            self.worker.reconcile(remote.operation_id)
        with self.assertRaises(ReconciliationError):
            self.worker.recover(uuid4())
        for limit in (0, True, 101):
            with self.assertRaises(ValidationError):
                self.worker.process_due(limit=limit)

    def test_invalid_configuration_and_scope_drift(self):
        with self.assertRaises(ValidationError):
            replace(SCOPE, supported=1)
        with self.assertRaises(ValidationError):
            RecoveryEngine(self.db, self.crm, worker_id=uuid4(), scope=SCOPE, lease=timedelta(0))
        self.unknown()
        with (
            patch.object(self.crm, "lookup_scope", side_effect=RuntimeError(PRIVATE)),
            self.assertRaises(ReconciliationError) as failure,
        ):
            self.worker.process_due()
        self.assertNotIn(PRIVATE, str(failure.exception))
        with (
            patch.object(
                self.crm, "lookup_scope", side_effect=[SCOPE, replace(SCOPE, namespace="b")]
            ),
            self.assertRaises(ReconciliationError),
        ):
            self.worker.process_due()
        self.assertFalse(self.crm.calls)

    def test_capacity_failure_fences_lookup_and_preserves_claim(self):
        op = self.unknown()
        lookup = self.db.apply(op, start(ClaimKind.RECONCILIATION, NOW))
        error = sqlite3.OperationalError()
        error.sqlite_errorcode = sqlite3.SQLITE_FULL
        with (
            patch.object(sqlite3, "connect", side_effect=error),
            self.assertRaises(StorageUnavailable),
        ):
            self.db.require_lookup(lookup)
        with self.assertRaisesRegex(StorageUnavailable, "suspended"):
            self.reopen().require_lookup(lookup)
        self.assertFalse(self.crm.calls)
        self.assertEqual(self.db.get(op.operation_id), lookup)
        self.db.resume_after_storage_check(self.db.storage_incident())
        self.crm.now += MINUTE
        self.assertIs(self.worker.recover(op.operation_id).state, State.UNKNOWN)
        self.assertFalse(self.crm.calls)

    def test_database_suspension_during_acquisition(self):
        op = self.unknown()
        with self.assertRaises(OperationError):
            self.db.require_lookup(op)
        original = self.db.require_lookup

        def suspend(active):
            self.db.suspend()
            original(active)

        with (
            patch.object(self.db, "require_lookup", side_effect=suspend),
            self.assertRaises(StorageUnavailable),
        ):
            self.worker.reconcile(op.operation_id)
        self.assertFalse(self.crm.calls)

    def test_lookup_expiry_before_and_after_database_guard(self):
        op = self.unknown()
        lookup = self.db.apply(op, start(ClaimKind.RECONCILIATION, NOW))
        self.crm.now += MINUTE
        with self.assertRaises(OperationError):
            self.db.require_lookup(lookup)
        self.worker.recover(op.operation_id)
        original = self.db.require_lookup

        def delayed(active):
            original(active)
            self.crm.now = active.claim.expires_at

        with (
            patch.object(self.db, "require_lookup", side_effect=delayed),
            self.assertRaises(ReconciliationError),
        ):
            self.worker.reconcile(op.operation_id)
        self.assertFalse(self.crm.calls)

    def test_missing_claim_refuses_lookup(self):
        op = self.unknown()
        with (
            patch.object(self.db, "apply", return_value=op),
            self.assertRaises(ReconciliationError),
        ):
            self.worker.reconcile(op.operation_id)
        self.assertFalse(self.crm.calls)

    def test_recovery_does_not_accept_a_late_result(self):
        op = self.unknown()

        def late(request):
            self.crm.now = request.lease_expires_at
            self.engine(self.reopen()).recover(op.operation_id)
            return self.crm.negative(request)

        self.crm.handler = late
        result = self.worker.recover(op.operation_id)
        self.assertEqual(result.state, State.UNKNOWN)
        self.assertFalse(self.db.get(op.operation_id).evidence)

    def test_lost_commit_acknowledgement_requires_reload(self):
        op = self.unknown()
        apply = self.db.apply

        def uncertain(expected, change):
            updated = apply(expected, change)
            if isinstance(change, Finish):
                raise StorageUnavailable(PRIVATE)
            return updated

        self.crm.handler = self.crm.negative
        with (
            patch.object(self.db, "apply", side_effect=uncertain),
            self.assertRaises(RecoveryUncommitted) as error,
        ):
            self.worker.recover(op.operation_id)
        self.assertEqual(error.exception.operation_id, op.operation_id)
        self.assertNotIn(PRIVATE, str(error.exception))
        self.assertEqual(self.reopen().find(KEY).state, State.RETRYABLE)
        self.assertFalse(self.crm.records.exists())

    def test_ten_workers_one_lookup(self):
        op = self.unknown()
        self.crm.handler = self.crm.weak
        gate = Barrier(10, timeout=30)

        def compete(_):
            ledger = self.reopen()
            apply = ledger.apply

            def synchronized(current, change):
                if isinstance(change, Start):
                    gate.wait()
                return apply(current, change)

            with patch.object(ledger, "apply", side_effect=synchronized):
                return self.engine(ledger).reconcile(op.operation_id)

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(compete, range(10)))
        self.assertEqual({r.reconciliation_count for r in results}, {1})
        self.assertEqual(len(self.crm.calls), 1)
        self.assertEqual(self.db.get(op.operation_id).state, State.UNKNOWN)

    def test_corrupt_discovery_identifier_fails_closed(self):
        self.unknown()
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("UPDATE operations SET operation_id = 'bad-id'")
            db.execute("UPDATE operation_intents SET operation_id = 'bad-id'")
        with self.assertRaises(StorageIntegrityError):
            self.worker.process_due()
        self.assertFalse(self.crm.calls)

    def test_real_clock_can_discover_empty_ledger(self):
        worker = RecoveryEngine(self.db, self.crm, scope=SCOPE, worker_id=uuid4())
        self.assertEqual(worker.process_due(), ())

    def test_consistency_lag_then_authoritative_match(self):
        result = submit(self.db, self.crm)
        self.crm.handler = self.crm.weak
        waiting = self.worker.reconcile(result.operation_id)
        self.assertEqual(waiting.state, State.UNKNOWN)
        self.assertFalse(waiting.reference)
        self.crm.now = waiting.next_action_at
        self.crm.handler = self.crm.find
        confirmed = self.engine(self.reopen()).reconcile(result.operation_id)
        self.assertEqual(confirmed.state, State.CONFIRMED)
        self.assertEqual(confirmed.reconciliation_count, 2)
        self.assertEqual(len(self.crm.records.read_text(encoding="ascii").splitlines()), 1)

    def test_previous_lookup_binding_is_rejected(self):
        op = self.unknown()
        self.crm.handler = self.crm.weak
        self.crm.now = self.worker.reconcile(op.operation_id).next_action_at
        previous = self.crm.calls[0]
        self.crm.handler = lambda _: self.crm.negative(previous)
        result = self.worker.reconcile(op.operation_id)
        self.assertEqual(result.state, State.MANUAL_REVIEW)
        self.assertEqual(result.effect, Effect.UNRESOLVED)

    def test_expired_receipt_is_ineligible(self):
        op = self.unknown()

        def expire(request):
            reply = self.crm.negative(request)
            self.crm.now += SECOND
            return replace(reply, proof=replace(reply.proof, expires_at=self.crm.now))

        self.crm.handler = expire
        self.assertEqual(self.worker.reconcile(op.operation_id).state, State.MANUAL_REVIEW)

    def test_scope_switch_during_lookup_discards_reply(self):
        op = self.unknown()

        def change_account(request):
            self.crm.scope = replace(SCOPE, route=replace(ROUTE, account="south"))
            return self.crm.negative(request)

        self.crm.handler = change_account
        with self.assertRaises(ReconciliationError):
            self.worker.reconcile(op.operation_id)
        stored = self.db.get(op.operation_id)
        self.assertEqual(stored.state, State.RECONCILING)
        self.assertFalse(stored.evidence)
        self.crm.now = stored.claim.expires_at
        self.assertEqual(self.worker.recover(op.operation_id).state, State.UNKNOWN)

    def test_batch_stops_on_storage_failure(self):
        self.unknown()
        self.unknown(replace(KEY, idempotency_key="second"))
        self.crm.handler = self.crm.negative
        original = self.db.apply

        def fail_commit(op, change):
            if isinstance(change, Finish):
                raise StorageUnavailable()
            return original(op, change)

        with (
            patch.object(self.db, "apply", side_effect=fail_commit),
            self.assertRaises(RecoveryUncommitted),
        ):
            self.worker.process_due()
        self.assertEqual(len(self.crm.calls), 1)
        self.assertEqual(len(self.db.recovery_due(SCOPE, at=NOW)), 1)

    def test_http_date_never_shortens_delay_after_restart(self):
        self.crm.now += timedelta(microseconds=250000)
        op = self.unknown()
        self.crm.handler = lambda r: replace(
            self.crm.weak(r), retry_after="Fri, 25 Dec 2026 00:03:00 GMT"
        )
        result = self.worker.reconcile(op.operation_id)
        self.assertEqual(result.next_action_at, self.crm.now + 3 * MINUTE)
        self.crm.now = NOW + 3 * MINUTE
        self.assertEqual(self.engine(self.reopen()).process_due(), ())


if __name__ == "__main__":
    child(Path(sys.argv[1]), sys.argv[2])
