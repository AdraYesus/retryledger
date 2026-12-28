"""Independent connections, simultaneous contenders and no sleep-based synchronization."""

import multiprocessing
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from uuid import UUID

from retryledger.domain.claims import ClaimKind
from retryledger.domain.errors import OperationConflict
from retryledger.domain.evidence import OperationIntent
from retryledger.domain.identity import OperationKey
from retryledger.domain.operation import Operation
from retryledger.domain.records import EventKind
from retryledger.infrastructure.storage.sqlite import SQLiteLedger
from retryledger.ports.storage import Finish, StaleSnapshot, Start

NOW = datetime(2026, 12, 25, tzinfo=UTC)
WORKERS = 10
_PROCESS_GATE = None


def propose(number: int, *, distinct: bool = False) -> Operation:
    return Operation(
        operation_id=UUID(int=number),
        correlation_id=UUID(int=100 + number),
        intent=OperationIntent(
            key=OperationKey("test", "crm", "tenant", "order-1"),
            operation_type="create",
            target="orders",
            payload={"units": number if distinct else 1},
            parameters={},
        ),
        registered_at=NOW,
    )


class ContentionTests(TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "test.db"
        self.ledger = SQLiteLedger(path, create=True, clock=lambda: NOW)
        self.clients = [
            SQLiteLedger(path, clock=lambda: NOW, timeout_ms=10000) for _ in range(WORKERS)
        ]

    def test_one_registration_and_one_claim(self) -> None:
        """DOM-QA-005/006: ten contenders share one durable winner."""
        barrier = Barrier(WORKERS, timeout=20)

        def register(i):
            candidate = propose(i + 1)
            barrier.wait()
            return self.clients[i].register(candidate)

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            results = list(pool.map(register, range(WORKERS)))
        self.assertEqual(sum(item.created for item in results), 1)
        winner = results[0].operation
        self.assertTrue(all(item.operation == winner for item in results))
        self.assertEqual(self.ledger.due(at=NOW), (winner.operation_id,))
        events = self.ledger.submissions(winner.operation_id)
        self.assertEqual(events.count(EventKind.DUPLICATE), WORKERS - 1)

        def claim(i):
            change = Start(
                kind=ClaimKind.EXECUTION,
                worker_id=UUID(int=10 + i),
                claim_id=UUID(int=20 + i),
                attempt_id=UUID(int=30 + i),
                expires_at=NOW + timedelta(minutes=1),
            )
            barrier.wait()
            try:
                return self.clients[i].apply(winner, change)
            except StaleSnapshot:
                return None

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            started = [item for item in pool.map(claim, range(WORKERS)) if item is not None]
        self.assertEqual(len(started), 1)
        running = started[0]
        self.assertEqual(len(running.attempts), 1)
        self.assertEqual(running.claim.fence, 1)
        self.assertEqual(len(running.events), 3)

        def finish(i):
            barrier.wait()
            try:
                return self.clients[i].apply(running, Finish(claim=running.claim))
            except StaleSnapshot:
                return None

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            done = [item for item in pool.map(finish, range(WORKERS)) if item is not None]
        self.assertEqual(len(done), 1)
        self.assertEqual(self.ledger.get(winner.operation_id), done[0])
        self.assertEqual(len(done[0].events), 4)

    def test_conflicting_submissions_do_not_replace_the_winner(self) -> None:
        barrier = Barrier(WORKERS, timeout=20)

        def compete(i):
            candidate = propose(i + 1, distinct=True)
            barrier.wait()
            try:
                return self.clients[i].register(candidate)
            except OperationConflict:
                return None

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            wins = [item for item in pool.map(compete, range(WORKERS)) if item is not None]
        self.assertEqual(len(wins), 1)
        winner = wins[0].operation
        self.assertEqual(self.ledger.get(winner.operation_id), winner)
        events = self.ledger.submissions(winner.operation_id)
        self.assertEqual(events.count(EventKind.CONFLICT), WORKERS - 1)


def _initialize_worker(barrier):
    global _PROCESS_GATE
    _PROCESS_GATE = barrier


def _process_registration(path, n):
    ledger = SQLiteLedger(path, timeout_ms=10000, clock=lambda: NOW)
    _PROCESS_GATE.wait(timeout=30)
    result = ledger.register(propose(n))
    return result.created, result.operation.operation_id


class ProcessTests(TestCase):
    def test_process_registration(self) -> None:
        """Independent interpreters must agree on the canonical operation ID."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "competition.db"
            ledger = SQLiteLedger(path, create=True, clock=lambda: NOW)
            context = multiprocessing.get_context("spawn")
            gate = context.Barrier(4)
            with ProcessPoolExecutor(
                4, mp_context=context, initializer=_initialize_worker, initargs=(gate,)
            ) as pool:
                tasks = [pool.submit(_process_registration, path, n) for n in range(1, 5)]
                results = [task.result(timeout=60) for task in tasks]
            self.assertEqual(sum(created for created, _ in results), 1)
            self.assertEqual(len({oid for _, oid in results}), 1)
            self.assertEqual(len(ledger.submissions(results[0][1])), 4)
