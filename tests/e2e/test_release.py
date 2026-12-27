"""Release regressions on disposable files, including a host-controlled restore."""

import sqlite3
import ssl
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import httpx

from retryledger.config.settings import Settings
from retryledger.domain.lifecycle import State
from retryledger.infrastructure.providers._transport import Bearer
from retryledger.infrastructure.providers.generic import GenericHTTP
from retryledger.infrastructure.storage.recovery import SQLiteRecoveryLedger
from retryledger.ports.storage import StorageUnavailable
from retryledger.sdk import Client


class ReleaseTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / "current.db"
        self.snapshot = Path(folder) / "quarantined.db"
        self.requests = 0
        self.invalid_tls = False
        origin = "https://orders.example.org"
        self.provider = self.enterContext(
            GenericHTTP(
                namespace="release",
                account="test",
                url=origin + "/orders",
                credentials=lambda: Bearer(origin=origin, account="test", token="offline"),
                mock=httpx.MockTransport(self.send),
            )
        )
        self.client = self.enterContext(
            Client(Settings(path=self.path), self.provider, create=True)
        )

    def send(self, request):
        self.requests += 1
        if self.invalid_tls:
            raise ssl.SSLCertVerificationError("simulated untrusted chain")
        return httpx.Response(
            201, json={"status": "completed", "idempotency_key": request.headers["idempotency-key"]}
        )

    def snapshot_before_second_write(self):
        first = self.client.execute("first", {"n": 1})
        with (
            closing(sqlite3.connect(self.path, autocommit=True)) as source,
            closing(sqlite3.connect(self.snapshot, autocommit=True)) as target,
        ):
            source.backup(target)
        self.client.execute("second", {"n": 2})
        restored = SQLiteRecoveryLedger(self.snapshot)
        restored.suspend()
        return first

    def test_backup_snapshot(self):
        first = self.snapshot_before_second_write()
        with Client(Settings(path=self.snapshot), self.provider) as restored:
            self.assertEqual(restored.get(first.operation_id), first)
            self.assertEqual(
                restored.history(first.operation_id), self.client.history(first.operation_id)
            )
            self.assertIsNone(restored.find("second"))
            self.assertIsNotNone(self.client.find("second"))

    def test_stale_restore_blocks_missing_write_after_reopen(self):
        self.snapshot_before_second_write()
        with (
            Client(Settings(path=self.snapshot), self.provider) as restored,
            self.assertRaises(StorageUnavailable),
        ):
            restored.execute("second", {"n": 2})
        self.assertEqual(self.requests, 2)

    def test_certificate_failure_never_replays(self):
        self.invalid_tls = True
        initial = self.client.execute("first", {"n": 1})
        self.assertEqual(initial.state, State.UNKNOWN)
        self.invalid_tls = False
        self.assertEqual(self.client.execute("first", {"n": 1}), initial)
        self.assertEqual(self.requests, 1)

    def test_generated_nested_order_invariance(self):
        for index in range(100):
            row = {str(i): [index, None, bool(i % 2)] for i in range(index % 12 + 2)}
            rev = dict(reversed(row.items()))
            a = self.client.execute(str(index), {"row": row})
            self.assertEqual(a.state, State.SUCCEEDED)
            self.assertEqual(self.client.execute(str(index), {"row": rev}), a)
        self.assertEqual(self.requests, 100)
