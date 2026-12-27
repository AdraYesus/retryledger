"""Faults use disposable files and child processes only."""

import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from retryledger.cli.commands import inspect_operation
from retryledger.domain.claims import ClaimKind
from retryledger.domain.evidence import OperationIntent
from retryledger.domain.identity import OperationKey
from retryledger.domain.lifecycle import Effect, State
from retryledger.domain.operation import Operation
from retryledger.infrastructure.storage.sqlite import SQLiteLedger
from retryledger.ports.storage import Action, Start, StorageIntegrityError, StorageUnavailable

NOW = datetime(2026, 12, 25, tzinfo=UTC)
OP = Operation(
    operation_id=UUID(int=1),
    correlation_id=UUID(int=2),
    intent=OperationIntent(
        key=OperationKey("demo", "crm", "test", "request"),
        operation_type="create",
        target="orders",
        payload={},
        parameters={},
    ),
    registered_at=NOW,
)
START = Start(
    kind=ClaimKind.EXECUTION,
    worker_id=UUID(int=3),
    claim_id=UUID(int=4),
    attempt_id=UUID(int=5),
    expires_at=NOW + timedelta(minutes=1),
)


def deny_insert(table):
    connect = sqlite3.connect

    def protected(*args, **kwargs):
        db = connect(*args, **kwargs)

        def authorize(action, name, column, database, trigger):
            if action == sqlite3.SQLITE_INSERT and name == table:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(authorize)
        return db

    return patch.object(sqlite3, "connect", protected)


_CHILD = """
import os
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = ['src', 'tests/failure_injection']
from test_sqlite_failures import NOW, OP, START, SQLiteLedger

ledger = SQLiteLedger(Path(sys.argv[1]), clock=lambda: NOW)
connect = sqlite3.connect

class Interrupt(sqlite3.Connection):
    def execute(self, sql, *args, **kwargs):
        if sql == 'COMMIT' and sys.argv[2] == 'before':
            os._exit(71)
        result = super().execute(sql, *args, **kwargs)
        if sql == 'COMMIT':
            os._exit(72)
        return result

with patch.object(sqlite3, 'connect', lambda *a, **kw: connect(*a, **kw, factory=Interrupt)):
    ledger.apply(OP, START)
"""


class FailureTests(TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "fault.db"

    def create(self):
        return SQLiteLedger(self.path, create=True, clock=lambda: NOW)

    def test_migration_is_atomic_and_never_automatically_recreated(self) -> None:
        with deny_insert("schema_migrations"), self.assertRaises(StorageIntegrityError):
            self.create()
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            self.assertEqual(db.execute("SELECT * FROM sqlite_schema").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))
        with self.assertRaises(StorageIntegrityError):
            SQLiteLedger(self.path)
        with self.assertRaises(StorageUnavailable):
            self.create()

    def test_registration_audit_failure_rolls_back_every_row(self) -> None:
        ledger = self.create()
        for table in ("operation_intents", "operation_events", "submission_events"):
            with deny_insert(table), self.assertRaises(StorageIntegrityError):
                ledger.register(OP)
            self.assertIsNone(ledger.get(OP.operation_id))
            self.assertIsNone(ledger.find(OP.intent.identity.key))
            self.assertEqual(ledger.submissions(OP.operation_id), ())

    def test_failed_start_does_not_consume_attempt_or_fence(self) -> None:
        ledger = self.create()
        ledger.register(OP)
        for table in ("operation_attempts", "operation_claims", "operation_events"):
            with deny_insert(table), self.assertRaises(StorageIntegrityError):
                ledger.apply(OP, START)
            self.assertEqual(SQLiteLedger(self.path).get(OP.operation_id), OP)
        self.assertEqual(ledger.apply(OP, START).claim.fence, 1)

    def test_corruption_stops_reads_and_writes(self) -> None:
        for index, statement in enumerate(
            (
                "DELETE FROM operation_intents",
                "DELETE FROM operation_events",
                "UPDATE operations SET revision=9",
                "UPDATE operation_intents SET digest=printf('%064d', 1)",
            )
        ):
            self.path = self.path.with_name(f"invalid-{index}.db")
            ledger = self.create()
            ledger.register(OP)
            with closing(sqlite3.connect(self.path, autocommit=True)) as db:
                db.execute(statement)
            with self.assertRaises(StorageIntegrityError):
                ledger.get(OP.operation_id)
            with self.assertRaises(StorageIntegrityError):
                ledger.apply(OP, START)

    def test_database_disappears_without_empty_replacement(self) -> None:
        ledger = self.create()
        ledger.register(OP)
        self.path.unlink()
        with self.assertRaises(StorageUnavailable):
            ledger.apply(OP, START)
        self.assertFalse(self.path.exists())

    def test_integrity_check_rejects_orphans(self) -> None:
        self.create()
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("INSERT INTO provider_references VALUES ('absent','example')")
        with self.assertRaises(StorageIntegrityError):
            SQLiteLedger(self.path)

    def test_random_file_is_rejected_with_sanitized_error(self) -> None:
        self.path.write_bytes(b"invalid sqlite data" * 64)
        with self.assertRaises(StorageIntegrityError) as caught:
            SQLiteLedger(self.path)
        self.assertNotIn(self.path.name, str(caught.exception))

    def test_read_only_dispatch_is_blocked(self) -> None:
        ledger = self.create()
        ledger.register(OP)
        running = ledger.apply(OP, START)
        connect = sqlite3.connect

        def readonly(filename, **kwargs):
            return connect(filename.replace("mode=rw", "mode=ro"), **kwargs)

        with patch.object(sqlite3, "connect", readonly):
            with self.assertRaises(StorageUnavailable):
                ledger.register(OP)
            with self.assertRaises(StorageUnavailable):
                ledger.require_dispatch(
                    running,
                    running.claim,
                    key=OP.intent.identity.key,
                    operation_type="create",
                    target="orders",
                    payload={},
                    parameters={},
                )
        self.assertEqual(ledger.get(OP.operation_id), running)

    def test_full_database_rolls_back_registration(self) -> None:
        ledger = self.create()
        peer = SQLiteLedger(self.path, clock=lambda: NOW)
        connect = sqlite3.connect

        def bounded(*args, **kwargs):
            db = connect(*args, **kwargs)
            count = db.execute("PRAGMA page_count").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={count}")
            return db

        recorded = []
        with patch.object(sqlite3, "connect", bounded):
            for number in range(1, 101):
                proposal = Operation(
                    operation_id=UUID(int=number),
                    correlation_id=OP.correlation_id,
                    intent=OperationIntent(
                        key=OperationKey("demo", "crm", "test", f"{number:0256d}"),
                        operation_type="create",
                        target="orders",
                        payload={},
                        parameters={},
                    ),
                    registered_at=NOW,
                )
                try:
                    ledger.register(proposal)
                except StorageUnavailable as error:
                    self.assertEqual(error.__context__.sqlite_errorcode, sqlite3.SQLITE_FULL)
                    break
                recorded.append(proposal)
            else:
                self.fail("Expected a page-limit failure")
        self.assertTrue(recorded)
        self.assertIsNone(ledger.get(proposal.operation_id))
        self.assertEqual(ledger.submissions(proposal.operation_id), ())
        self.assertEqual(ledger.get(recorded[-1].operation_id), recorded[-1])

        for client in (ledger, peer, SQLiteLedger(self.path, clock=lambda: NOW)):
            with self.assertRaisesRegex(StorageUnavailable, "suspended"):
                client.register(proposal)
        incident = peer.storage_incident()
        self.assertIsNotNone(incident)
        with self.assertRaises(StorageUnavailable):
            peer.resume_after_storage_check("wrong")
        peer.resume_after_storage_check(incident)
        self.assertTrue(ledger.register(proposal).created)
        with self.assertRaises(StorageUnavailable):
            ledger.resume_after_storage_check(incident)

    def test_process_exit_at_commit_boundary(self) -> None:
        """Before commit nothing survives. After commit a leased attempt must be recovered."""
        ledger = self.create()
        ledger.register(OP)
        for phase, expected in (("before", 71), ("after", 72)):
            result = subprocess.run(
                [sys.executable, "-B", "-c", _CHILD, str(self.path), phase],
                cwd=Path(__file__).resolve().parents[2],
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, expected)
            reopened = SQLiteLedger(self.path, clock=lambda: START.expires_at)
            recovered = reopened.get(OP.operation_id)
            incident = reopened.storage_incident()
            self.assertIsNotNone(incident)
            with self.assertRaisesRegex(StorageUnavailable, "suspended"):
                ledger.register(OP)
            reopened.resume_after_storage_check(incident)
            self.assertEqual(reopened.get(OP.operation_id), recovered)
            if phase == "before":
                self.assertEqual(recovered, OP)
            else:
                self.assertIs(recovered.state, State.EXECUTING)
                self.assertEqual(len(recovered.attempts), 1)
                self.assertEqual(len(recovered.events), 3)
                interrupted = reopened.apply(recovered, Action.EXPIRE)
                self.assertIs(interrupted.state, State.UNKNOWN)
                self.assertIs(interrupted.effect, Effect.UNRESOLVED)
                self.assertEqual(reopened.get(OP.operation_id), interrupted)

    def test_guard_missing_invalid_or_wrong_ledger_blocks_writes(self):
        ledger = self.create()
        ledger.register(OP)
        path = ledger._db.guard.path
        path.unlink()
        self.assertTrue(ledger._db.guard.blocked())
        with self.assertRaises(StorageUnavailable):
            ledger.register(OP)
        ledger.prepare_guard()
        with self.assertRaises(StorageUnavailable):
            ledger.prepare_guard()
        with self.assertRaises(StorageUnavailable):
            ledger.register(OP)
        ledger.resume_after_storage_check(ledger.storage_incident())
        self.assertIsNone(ledger.storage_incident())
        other = SQLiteLedger(self.path.with_suffix(".other"), create=True)
        for invalid in (b"", other._db.guard.path.read_bytes(), b"+" + b"a" * 64):
            path.write_bytes(invalid)
            with self.assertRaises(StorageIntegrityError):
                ledger.register(OP)
            self.assertEqual(ledger.get(OP.operation_id), OP)
        path.unlink()
        path.mkdir()
        with self.assertRaises(StorageIntegrityError):
            ledger.register(OP)

    def test_guard_lock_and_sync_failure_precede_sql(self):
        ledger = self.create()
        peer = SQLiteLedger(self.path, timeout_ms=0, clock=lambda: NOW)
        with ledger._db.guard.locked(), self.assertRaises(StorageUnavailable):
            peer.register(OP)
        with (
            patch("os.fsync", side_effect=OSError()),
            patch.object(sqlite3, "connect") as connect,
            self.assertRaises(StorageUnavailable),
        ):
            ledger.register(OP)
        connect.assert_not_called()
        self.assertIsNone(peer.get(OP.operation_id))
        with self.assertRaises(StorageUnavailable):
            peer.register(OP)
        peer.resume_after_storage_check(peer.storage_incident())
        self.assertTrue(peer.register(OP).created)

    def test_failed_guard_clear_after_commit_is_conservative(self):
        ledger = self.create()
        with (
            patch("os.fsync", side_effect=[None, OSError(), None]),
            self.assertRaises(StorageUnavailable),
        ):
            ledger.register(OP)
        self.assertEqual(ledger.get(OP.operation_id), OP)
        incident = ledger.storage_incident()
        self.assertIsNotNone(incident)
        with self.assertRaises(StorageUnavailable):
            ledger.apply(OP, START)
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            db.execute("UPDATE operations SET revision=9")
        with self.assertRaises(StorageIntegrityError):
            ledger.resume_after_storage_check(incident)
        self.assertEqual(ledger.storage_incident(), incident)

    def test_capacity_fault_during_dispatch_blocks_peer_and_manual_hold_wins(self):
        ledger = self.create()
        ledger.register(OP)
        running = ledger.apply(OP, START)
        peer = SQLiteLedger(self.path, clock=lambda: NOW)

        def dispatch(client):
            client.require_dispatch(
                running,
                running.claim,
                key=OP.intent.identity.key,
                operation_type="create",
                target="orders",
                payload={},
                parameters={},
            )

        error = sqlite3.OperationalError()
        error.sqlite_errorcode = sqlite3.SQLITE_IOERR_WRITE
        with (
            patch.object(sqlite3, "connect", side_effect=error),
            self.assertRaises(StorageUnavailable),
        ):
            dispatch(ledger)
        with self.assertRaisesRegex(StorageUnavailable, "suspended"):
            dispatch(peer)
        self.assertEqual(ledger.get(OP.operation_id), running)
        incident = peer.storage_incident()
        ledger.suspend()
        with self.assertRaises(StorageUnavailable):
            peer.resume_after_storage_check(incident)
        self.assertEqual(ledger.storage_incident(), incident)

    def test_recovery_lock_second_incident_and_cli(self):
        ledger = self.create()
        ledger.register(OP)
        peer = SQLiteLedger(self.path, timeout_ms=0, clock=lambda: NOW)

        def trip():
            error = sqlite3.OperationalError()
            error.sqlite_errorcode = sqlite3.SQLITE_FULL
            with (
                patch.object(sqlite3, "connect", side_effect=error),
                self.assertRaises(StorageUnavailable),
            ):
                ledger.register(OP)
            return peer.storage_incident()

        first = trip()
        self.assertTrue(inspect_operation(self.path, OP.operation_id, history=True)["suspended"])
        with ledger._db.guard.locked(), self.assertRaises(StorageUnavailable):
            peer.resume_after_storage_check(first)
        ledger.resume_after_storage_check(first)
        self.assertFalse(inspect_operation(self.path, OP.operation_id, history=True)["suspended"])
        second = trip()
        self.assertNotEqual(first, second)
        with self.assertRaises(StorageUnavailable):
            peer.resume_after_storage_check(first)
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(StorageUnavailable):
                peer.resume_after_storage_check(second)
            db.execute("ROLLBACK")
        self.assertEqual(peer.storage_incident(), second)
        peer.resume_after_storage_check(second)
        self.assertFalse(ledger.register(OP).created)

    def test_recovery_rejects_foreign_key_damage(self):
        ledger = self.create()
        ledger._db.guard.path.unlink()
        ledger.prepare_guard()
        incident = ledger.storage_incident()
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("INSERT INTO provider_references VALUES ('absent','example')")
        with self.assertRaises(StorageIntegrityError):
            ledger.resume_after_storage_check(incident)
        self.assertEqual(ledger.storage_incident(), incident)

    def test_short_guard_write_and_rollback_fault(self):
        ledger = self.create()
        connect = sqlite3.connect

        class Limited(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql == "COMMIT":
                    error = sqlite3.OperationalError()
                    error.sqlite_errorcode = sqlite3.SQLITE_FULL
                    raise error
                if sql == "ROLLBACK":
                    raise sqlite3.OperationalError()
                return super().execute(sql, *args, **kwargs)

        def limited(*args, **kwargs):
            return connect(*args, **kwargs, factory=Limited)

        with patch.object(sqlite3, "connect", limited), self.assertRaises(StorageUnavailable):
            ledger.register(OP)
        self.assertIsNone(ledger.get(OP.operation_id))
        self.assertIsNotNone(ledger.storage_incident())
        with (
            ledger._db.guard.locked() as file,
            patch.object(file, "write", return_value=0),
            self.assertRaisesRegex(StorageUnavailable, "Incomplete"),
        ):
            ledger._db.guard._clear(file)

    def test_waiting_writer_sees_incident_after_sqlite_releases_its_lock(self):
        ledger = self.create()
        peer = SQLiteLedger(self.path, clock=lambda: NOW)
        with (
            self.assertRaisesRegex(StorageUnavailable, "storage fault"),
            ledger._db.transaction(write=True) as db,
        ):
            db.execute("ROLLBACK")
            immediate = SQLiteLedger(self.path, timeout_ms=0, clock=lambda: NOW)
            with self.assertRaisesRegex(StorageUnavailable, "guard unavailable"):
                immediate.register(OP)
            error = sqlite3.OperationalError()
            error.sqlite_errorcode = sqlite3.SQLITE_FULL
            raise error
        with self.assertRaisesRegex(StorageUnavailable, "suspended"):
            peer.register(OP)
        self.assertIsNone(ledger.get(OP.operation_id))
