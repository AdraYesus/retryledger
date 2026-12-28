"""Durability settings, migrations, path handling and minimal persisted data."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import UUID

from retryledger.domain.errors import ValidationError
from retryledger.domain.evidence import OperationIntent
from retryledger.domain.identity import OperationKey
from retryledger.domain.operation import Operation
from retryledger.infrastructure.storage.sqlite import SQLiteLedger
from retryledger.ports.storage import Action, StorageIntegrityError, StorageUnavailable


def registration() -> Operation:
    return Operation(
        operation_id=UUID(int=12),
        correlation_id=UUID(int=13),
        registered_at=datetime(2020, 1, 1, tzinfo=UTC),
        intent=OperationIntent(
            key=OperationKey("sample", "crm", "store", "item"),
            operation_type="create",
            target="orders",
            payload={"message": "fake-payload-do-not-store"},
            parameters={"route": "fake-parameters-do-not-store"},
        ),
    )


class FileTests(TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ledger #1 % \u1200.db"

    def execute(self, sql: str) -> None:
        with closing(sqlite3.connect(self.path, autocommit=True)) as db:
            db.execute(sql)

    def test_settings_on_fresh_connections(self) -> None:
        ledger = SQLiteLedger(self.path, create=True, timeout_ms=457)
        for _ in range(2):
            with ledger._db.transaction(write=False) as db:
                self.assertTrue(db.in_transaction)
                for name, value in (
                    ("foreign_keys", 1),
                    ("trusted_schema", 0),
                    ("synchronous", 2),
                    ("journal_mode", "wal"),
                    ("busy_timeout", 457),
                    ("user_version", 1),
                ):
                    self.assertEqual(db.execute(f"PRAGMA {name}").fetchone(), (value,))
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        with self.assertRaises(StorageUnavailable):
            SQLiteLedger(self.path, create=True)
        self.assertEqual(SQLiteLedger(self.path).submissions(UUID(int=1)), ())

    def test_missing_files_are_never_silently_created(self) -> None:
        with self.assertRaises(StorageUnavailable) as caught:
            SQLiteLedger(self.path)
        self.assertFalse(self.path.exists())
        self.assertNotIn(self.path.name, str(caught.exception))
        for limit in (True, -1, 30_001):
            with self.assertRaises(ValidationError):
                SQLiteLedger(self.path, create=True, timeout_ms=limit)
        with self.assertRaises(ValidationError):
            SQLiteLedger(self.path, create=1)
        with self.assertRaises(ValidationError):
            SQLiteLedger(Path(":memory:"), create=True)
        Path(str(self.path) + "-wal").touch()
        with self.assertRaises(StorageIntegrityError):
            SQLiteLedger(self.path, create=True)
        self.assertFalse(self.path.exists())

    def test_foreign_database_is_left_alone(self) -> None:
        self.execute("CREATE TABLE unrelated (n INTEGER)")
        before = self.path.read_bytes()
        with self.assertRaises(StorageIntegrityError):
            SQLiteLedger(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_file_replacement_is_detected(self) -> None:
        old = SQLiteLedger(self.path, create=True)
        other = self.path.with_name("new.db")
        SQLiteLedger(other, create=True)
        other.replace(self.path)
        with self.assertRaises(StorageIntegrityError):
            old.register(registration())

    def test_suspension_survives_reopen_and_blocks_existing_clients(self) -> None:
        original = SQLiteLedger(self.path, create=True)
        pending = original.register(registration()).operation
        SQLiteLedger(self.path).suspend()
        for ledger in (original, SQLiteLedger(self.path)):
            self.assertEqual(ledger.get(pending.operation_id), pending)
            with self.assertRaises(StorageUnavailable):
                ledger.apply(pending, Action.CANCEL)
            with self.assertRaises(StorageUnavailable):
                ledger.register(registration())

    def test_no_payload_or_parameters_in_database_or_wal(self) -> None:
        ledger = SQLiteLedger(self.path, create=True)
        with closing(sqlite3.connect(self.path, autocommit=True)) as reader:
            reader.execute("SELECT * FROM operations").fetchall()
            ledger.register(registration())
            wal = Path(str(self.path) + "-wal")
            self.assertTrue(wal.exists())
            for path in (self.path, wal):
                data = path.read_bytes()
                self.assertNotIn(b"fake-payload-do-not-store", data)
                self.assertNotIn(b"fake-parameters-do-not-store", data)
        data = self.path.read_bytes()
        self.assertNotIn(b"fake-payload-do-not-store", data)
        self.assertNotIn(b"fake-parameters-do-not-store", data)

    def test_unknown_versions_and_schema_changes_are_rejected(self) -> None:
        for index, sql in enumerate(
            (
                "PRAGMA user_version=2",
                "PRAGMA application_id=0",
                "DROP INDEX due_operations",
                "UPDATE schema_migrations SET checksum='other'",
                "DELETE FROM ledger_meta",
                "UPDATE ledger_meta SET ledger_id='bad'",
                "UPDATE ledger_meta SET ledger_id=printf('%032d',0)",
                "CREATE TRIGGER unexpected AFTER INSERT ON operations BEGIN SELECT 1; END",
            )
        ):
            path = self.path.with_name(f"wrong-{index}.db")
            ledger = SQLiteLedger(path, create=True)
            with closing(sqlite3.connect(path, autocommit=True)) as conn:
                conn.execute(sql)
            with self.assertRaises(StorageIntegrityError):
                SQLiteLedger(path)
            with self.assertRaises(StorageIntegrityError):
                ledger.register(registration())

    def test_busy_timeout_and_clean_retry(self) -> None:
        ledger = SQLiteLedger(self.path, create=True, timeout_ms=0)
        with closing(sqlite3.connect(self.path, autocommit=True)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            with self.assertRaises(StorageUnavailable):
                ledger.register(registration())
            blocker.execute("ROLLBACK")
        self.assertTrue(ledger.register(registration()).created)


class WalRuntimeTests(TestCase):
    def test_runtime_boundaries(self) -> None:
        from unittest.mock import patch

        from retryledger.infrastructure.storage._database import _require_wal_fix

        for version in ((3, 44, 5), (3, 50, 4), (3, 50, 6), (3, 51, 0), (3, 51, 2)):
            with (
                patch.object(sqlite3, "sqlite_version_info", version),
                self.assertRaisesRegex(StorageUnavailable, "WAL-reset"),
            ):
                _require_wal_fix()
        for version in ((3, 44, 6), (3, 50, 7), (3, 51, 3), (3, 55, 0)):
            with patch.object(sqlite3, "sqlite_version_info", version):
                _require_wal_fix()

    def test_rejected_runtime_never_opens_or_creates(self) -> None:
        from unittest.mock import patch

        with TemporaryDirectory() as folder:
            path = Path(folder) / "blocked.db"
            with (
                patch.object(sqlite3, "sqlite_version_info", (3, 50, 4)),
                patch.object(sqlite3, "connect") as connect,
            ):
                with self.assertRaisesRegex(StorageUnavailable, "WAL-reset"):
                    SQLiteLedger(path, create=True)
                self.assertEqual(list(Path(folder).iterdir()), [])
                path.write_bytes(b"unchanged")
                with self.assertRaisesRegex(StorageUnavailable, "WAL-reset"):
                    SQLiteLedger(path)
                self.assertEqual(path.read_bytes(), b"unchanged")
                connect.assert_not_called()

    def test_checkpoint_and_reopen_after_registration(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "checkpoint.db"
            ledger = SQLiteLedger(path, create=True)
            op = registration()
            with closing(sqlite3.connect(path, autocommit=True)) as other:
                other.execute("PRAGMA synchronous=FULL")
                self.assertTrue(ledger.register(op).created)
                result = other.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                self.assertEqual(result, (0, 0, 0))
            reopened = SQLiteLedger(path)
            self.assertFalse(reopened.register(op).created)
            with reopened._db.transaction(write=False) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(db.execute("PRAGMA synchronous").fetchone(), (2,))
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
