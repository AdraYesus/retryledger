# Release qualification

Development version 0.1.0.dev1 is based on signed BUILD-008
checkpoint `f1af2e5fa502a07afe805b656085508b3cdba088`. Final disposition
is recorded separately in release evidence.

The checkpoint passed 261 local tests (98.86% combined coverage), nine hosted
compatibility jobs, four clean installs and the distribution checks. Those
results belong to the earlier development tree; qualify the exact versioned
candidate before publication.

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

### Known performance limitation (K-02)

A post-fix Linux diagnostic at f1af2e5 used Python 3.12.16, SQLite 3.55.0,
HTTPX 0.28.1 (not the locked 0.29.0), WAL and FULL, and mock providers.

| Operations / workers | p95 (ms) | Proposed 50 ms objective |
| --- | ---: | --- |
| 100 / 1 | 6.125 | Met |
| 1,000 / 1 | 7.340 | Met |
| 1,000 / 5 | 119.986 | Missed |
| 10,000 / 10 | 242.358 | Missed |
| 10,000 / 20 | 438.662 | Missed |

The results are diagnostic only, not final locked release evidence. The
proposed 50 ms objective is unchanged. The pre-alpha preview is for offline
evaluation, not production or concurrent service-level commitments. A measured
miss requires explicit maintainer acceptance as a P2 limitation for this
preview; it is not a PASS or a waiver of a high/critical defect. Run all five
workloads once on the final locked preview and attach results to release notes.
No experimental writer was adopted.

### Recovery boundary (K-01)

The reproduced SQLite page-limit fault was corrected: rollback and suspension
persist across clients and restarts, and explicit recovery requires the
matching incident. Physical disk exhaustion and power loss were not tested.
Stop all writers, preserve the ledger and guard, verify capacity, identity
and integrity, and follow the operator guide before resumption. Quarantine
stale restores and reconcile unresolved operations before replay.

### Preview scope

Offline/mock evaluation of the synchronous SDK, local SQLite, generic HTTPS
receipts, HubSpot contacts and optional CLI. No live portal validation,
production support, external exactly-once guarantee, automated restore
detection, broader manual resolution or opt-in payload persistence is claimed.
Material AI assistance contributed to the implementation, tests, documentation
and qualification tooling. Maintainer acceptance must be recorded separately.

## Distribution checks

Use the exact lockfile and a fresh build directory. Run the offline suite, build
the documentation with strict warnings, build the sdist and wheel with Hatchling,
validate both with Twine and compare the packaged SDK source with the candidate.
Rebuild a wheel from the sdist and exercise the installed package from a clean directory.
A development artifact is for local validation only. No workflow in this candidate
publishes packages or requests write permissions.
