# Release qualification

The development version is 0.1.0.dev0. The previous local checkpoint is BUILD-007
at `eadf3291523ff9ebf552a97fc5b9fff65f09a60a`. Release approval is open.

## Evidence policy

Pair each result with a source revision or candidate digest, lockfile digest,
OS, Python version, SQLite source ID and test count. Evidence from a preview
belongs to that preview. Recheck the final tagged source and distribution hashes.
No high or critical issue may be waived. A passing test suite alone cannot authorize a release.

| Gate | Evidence needed |
|---|---|
| RG-001 | Maintainer review of authorship, attribution and license files |
| RG-002 | Review SDK, provider scope and unsupported operations with the decision register |
| RG-003 | Review every scenario in the [traceability matrix](requirements-traceability.md) |
| RG-004 | Review all 18 invariants and the CLR-001 cases |
| RG-005 | Line and branch results with at least 95% combined overall and in each component |
| RG-006 | Storage and provider contracts, account and evidence checks |
| RG-007 | Crash, contention, restore and failure injection evidence |
| RG-008 | Triage defects, document severity and verify fixes |
| RG-009 | Audit pinned dependencies and scan history and candidate for secrets |
| RG-010 | Nine CI runs across Linux, macOS and Windows on Python 3.12 through 3.14 |
| RG-011 | Run all five latency workloads with unmodified durability |
| RG-012 | Execute both README examples and verify documentation links |
| RG-013 | Review license, security, contribution and reporting policies |
| RG-014 | Inspect wheel and sdist, verify contents, metadata and checksums |
| RG-015 | Install in a fresh environment and exercise both CLI paths outside the source tree |
| RG-016 | Approved release notes, artifact provenance and signed tag |
| RG-017 | Explicit maintainer authorization before publication |
| RG-018 | Verify the public package from a new environment after publication |

## Storage and performance

The ledger requires SQLite 3.51.3 or newer, or the documented 3.44.6 or 3.50.7
backport of the [WAL-reset fix](https://sqlite.org/wal.html#walresetbug).
Check the application interpreter with
`python -c "import sqlite3; print(sqlite3.sqlite_version)"`.
An unrecognized older build raises `StorageUnavailable` before the ledger opens.
Verify the linked runtime again when changing interpreters or deployments.

Check [SQLite's WAL-reset advisory](https://sqlite.org/wal.html#walresetbug).
Require a fixed runtime or evidence of the vendor backport before using real data.
The host must isolate restored databases and suspend writes before admitting workers.
If a disk fills, stop writers, preserve files and verify the ledger before resumption.
Require the [write guard](../guides/developer-tools.md#storage-recovery) on every writer.
Verify the blocked state with a second client and a fresh process before recovery.
Guard synchronization adds I/O. Performance figures from earlier builds do not cover it.

With the checkout's src directory on PYTHONPATH run
`python benchmarks/execution/qualify.py --full`. Each case uses a disposable
WAL database, FULL synchronous mode, a 30-second busy timeout, separate clients
and one local mock receipt per distinct operation. Latency includes the SDK call,
SQLite contention and HTTPX mock work. Throughput includes worker startup.
The proposed p95 target is 50 ms. Report each workload separately.
The memory field measures process high-water RSS where available. Growth covers
the main database after connections close. The restart metric times reopening,
looking up one completed key and polling an empty recovery queue.
This benchmark cannot estimate live API latency.

## Distribution checks

Use the exact lockfile and a fresh build directory. Run the offline suite, build
the documentation with strict warnings, build the sdist and wheel with Hatchling,
validate both with Twine and compare the packaged SDK source with the candidate.
Rebuild a wheel from the sdist and exercise the installed package from a clean directory.
A development artifact is for local validation only. No workflow in this candidate
publishes packages or requests write permissions.
