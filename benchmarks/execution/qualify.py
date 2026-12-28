"""Measure full local SDK submissions against a zero-delay in-process receipt."""

import argparse
import json
import math
import os
import platform
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import httpx

from retryledger.config.settings import Settings
from retryledger.domain.lifecycle import State
from retryledger.infrastructure.providers._transport import Bearer
from retryledger.infrastructure.providers.generic import GenericHTTP
from retryledger.sdk import Client

MATRIX = ((100, 1), (1000, 1), (1000, 5), (10000, 10), (10000, 20))


def measure(count: int, workers: int) -> dict[str, object]:
    with TemporaryDirectory() as folder, ExitStack() as stack:
        path = Path(folder) / "bench.db"
        config = Settings(path=path, timeout_ms=30000)
        origin = "https://offline.example.org"
        barrier = Barrier(workers, timeout=60)
        sends = [0] * workers

        def make_client(index: int) -> Client:
            def receipt(request: httpx.Request) -> httpx.Response:
                sends[index % workers] += 1
                return httpx.Response(
                    201,
                    json={
                        "status": "completed",
                        "idempotency_key": request.headers["Idempotency-Key"],
                    },
                )

            provider = stack.enter_context(
                GenericHTTP(
                    namespace="bench",
                    account="local",
                    url=origin + "/orders",
                    credentials=lambda: Bearer(origin=origin, account="local", token="offline"),
                    mock=httpx.MockTransport(receipt),
                )
            )
            return stack.enter_context(Client(config, provider, create=index == 0))

        clients = [make_client(i) for i in range(workers)]
        initial = path.stat().st_size

        def submit(index: int) -> list[float]:
            samples = []
            barrier.wait()
            for number in range(index, count, workers):
                start = time.perf_counter_ns()
                result = clients[index].execute(str(number), {"units": 1})
                samples.append((time.perf_counter_ns() - start) / 1e6)
                if result.state is not State.SUCCEEDED:
                    raise RuntimeError("Submission did not complete")
            return samples

        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            batches = list(pool.map(submit, range(workers)))
        elapsed = time.perf_counter() - start
        samples = sorted(x for batch in batches for x in batch)
        if sum(sends) != count or len(samples) != count:
            raise RuntimeError("Unexpected write count")
        start = time.perf_counter()
        reopened = make_client(workers - 1 if workers > 1 else 1)
        last = reopened.find(str(count - 1))
        if last is None or last.state is not State.SUCCEEDED or reopened.process_due():
            raise RuntimeError("Durability check failed")
        restart = (time.perf_counter() - start) * 1000
        peak = None
        if sys.platform != "win32":
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if sys.platform == "darwin":
                peak //= 1024
        return {
            "operations": count,
            "workers": workers,
            "writes": sum(sends),
            "p50_ms": round(samples[(count - 1) // 2], 3),
            "p95_ms": round(samples[math.ceil(0.95 * count) - 1], 3),
            "p99_ms": round(samples[math.ceil(0.99 * count) - 1], 3),
            "throughput_per_second": round(count / elapsed, 2),
            "db_growth_bytes": path.stat().st_size - initial,
            "reopen_lookup_empty_poll_ms": round(restart, 3),
            "process_peak_rss_kib": peak,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            {
                "os": platform.platform(),
                "arch": platform.machine(),
                "cpu_count": os.cpu_count(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "httpx": httpx.__version__,
                "journal": "WAL",
                "synchronous": "FULL",
            }
        ),
        flush=True,
    )
    for scenario in MATRIX if args.full else MATRIX[:1]:
        print(json.dumps(measure(*scenario)), flush=True)
