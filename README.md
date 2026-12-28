# RetryLedger

**Verify before you retry.**

A durable Python SDK for safe API retries, operation tracking,
and evidence-driven reconciliation.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Status: Pre-alpha](https://img.shields.io/badge/status-pre--alpha-lightgrey.svg)
![Python target: 3.12-3.14](https://img.shields.io/badge/python%20target-3.12--3.14-blue.svg)

> **Pre-alpha evaluation only.** This development version is 0.1.0.dev1. Use disposable synthetic data and offline/mock providers. Do not
> use this preview for production writes or customer records. Release approval
> and final source qualification are tracked separately.

The ledger requires SQLite 3.51.3 or newer, or the documented 3.44.6 or 3.50.7
backport of the [WAL-reset fix](https://sqlite.org/wal.html#walresetbug).
Check the application interpreter with
`python -c "import sqlite3; print(sqlite3.sqlite_version)"`.
An unrecognized older build raises `StorageUnavailable` before the ledger opens.

Keep the ledger and its `.rlguard` file together. Stop all older writers before upgrading.
Existing ledgers without a guard start with writes blocked.
See [storage recovery](docs/guides/developer-tools.md#storage-recovery) before use.
Verify the linked runtime again when changing interpreters or deployments.

## Try a lost response

From the repository root with uv and Python 3.12–3.14 installed, run

```sh
uv run --locked python -m retryledger demo
uv run --locked python examples/offline_submission.py
```

The first command simulates one contact creation. The acknowledgement is lost.
RetryLedger records UNKNOWN, reopens the ledger and confirms the effect by lookup.
Submitting the same key again leaves the write count at one. The second command
shows a generic HTTP receipt. Both examples run on temporary files without credentials.

See the [developer guide](docs/guides/developer-tools.md) for scoped clients,
history, configuration and explicit retry dispatch. Review the
[qualification limits](docs/quality/qualification.md) before testing a workload.

## The problem

An API request can fail from the caller's perspective even when
the external operation has already succeeded.

Consider an application creating a customer record through
an external CRM API:

1. The application sends a create request.
2. The provider creates the customer record.
3. The response is lost or the connection times out.
4. The application cannot determine whether the record was created.
5. A blind retry may create a duplicate record.

Conventional retry policies address transient request failures,
but they cannot independently establish whether an external
business operation has already taken effect.

A failed request is not necessarily a failed operation.

## The approach

RetryLedger persists operation intent,
tracks execution attempts, classifies uncertain outcomes, and
reconciles external evidence before authorizing another attempt.

The objective is to make retry decisions explicit, durable,
traceable, and dependent on available evidence.

```mermaid
flowchart TD
    A[Persist operation intent] --> B[Execute operation]
    B --> C{Classify outcome}
    C -->|Verified success| D[Record success]
    C -->|Unknown outcome| E[Reconcile evidence]
    C -->|Known failure| F[Evaluate retry policy]
    E -->|Confirmed success| G[Record confirmed outcome]
    E -->|Safe replay established| F
    E -->|Inconclusive| H[Defer or request manual review]
    F -->|Authorized| I[Schedule controlled retry]
    F -->|Not authorized| J[Stop or request manual review]
    I --> K[Revalidate authorization]
    K -->|Valid| B
    K -->|Invalid| H
```

The host schedules recovery and explicitly dispatches eligible writes.

## Current capabilities

- Durable operation registration and execution history.
- Scoped operation identity and immutable intent fingerprints.
- Duplicate submission detection and conflict handling.
- Explicit operation lifecycle and outcome uncertainty tracking.
- Provider-aware outcome classification.
- Evidence-driven reconciliation.
- Bounded retries with configurable backoff and jitter.
- Transactional local persistence.
- Crash recovery and guarded operation ownership.
- Structured audit events.
- Explicit manual review for unresolved outcomes.
- Extensible provider and storage interfaces.
- Optional command-line tooling.

## Architecture

RetryLedger is designed as an embeddable Python SDK using
a modular ports-and-adapters architecture.

| Layer | Responsibility |
| --- | --- |
| Public SDK | Application-facing interfaces |
| Application | Execution, reconciliation and recovery coordination |
| Domain | Operation identity, lifecycle, evidence and retry policies |
| Ports | Provider and persistence contracts |
| Infrastructure | HTTP transport, storage and provider implementations |
| CLI | Optional inspection and operational tooling |

SQLite is the initial persistence backend. PostgreSQL
support is deferred until the core storage contract and
reliability behavior have been validated.

The SDK is intended to remain framework-independent and
usable without a mandatory hosted service.

## Reliability boundaries

RetryLedger is not intended to promise universal exactly-once
execution across independent external systems.

Its ability to authorize a safe retry depends on provider
capabilities, operation identity, available evidence, and
the applicable retry policy.

Local transaction guarantees and worker fencing do not
prevent every possible external side effect.

An unresolved operation must remain explicitly unresolved
when available evidence cannot establish its outcome.

## Provider boundaries

- Generic HTTPS POST requires a correlated completion receipt. An uncertain
  outcome needs review because there is no general-purpose provider lookup.
- HubSpot contact creation and reconciliation require an account-bound token,
  a verified unique operation property and a fingerprint property.
  The contract suite uses simulated contacts. Live portal verification remains open.

## Technology

| Component | Technology |
| --- | --- |
| Language | Python |
| Target Python versions | 3.12, 3.13 and 3.14 |
| HTTP transport | HTTPX |
| Boundary validation | Pydantic |
| Initial storage | SQLite |
| Optional CLI | Typer |
| Dependency management | uv |
| Build backend | Hatchling |
| Code quality | Ruff and Mypy |
| Testing | Pytest, Hypothesis and RESPX |

The initial development environment uses Python 3.14.11 on Windows.
The signed development checkpoint f1af2e5 passed nine hosted jobs across
Ubuntu, Windows and macOS with Python 3.12–3.14. The versioned release
candidate requires qualification against its own exact source and lock.

## Development checks

```sh
uv sync --locked --all-groups --all-extras
uv run --locked --no-sync ruff check src tests examples benchmarks
uv run --locked --no-sync mypy --strict src/retryledger
uv run --locked --no-sync pytest tests -o pythonpath=src --cov=retryledger --cov-branch --cov-fail-under=95
```

The development version is `0.1.0.dev1`. This is not a stable,
production-supported or published release claim. Concurrent SQLite latency
missed the proposed 50 ms p95 objective in diagnostic measurements. See the
[qualification limits](docs/quality/qualification.md) for evidence and scope.
No latency or service-level guarantee is made.

## Engineering documentation

- [System architecture](docs/architecture/OSS-SAF-001_System_Architecture.md)
- [Technology stack](docs/architecture/OSS-SAF-002_Technology_Stack.md)
- [Domain model](docs/architecture/OSS-SAF-003_Domain_Model.md)
- [Security and reliability](docs/architecture/OSS-SAF-004_Security_and_Reliability.md)
- [Testing and release strategy](docs/architecture/OSS-SAF-005_Testing_and_Release.md)
- [Architecture decisions](docs/decisions/decision-register.md)
- [Requirements traceability](docs/quality/requirements-traceability.md)
- [Engineering build protocol](docs/development/build-protocol.md)
- [Project roadmap](docs/roadmap.md)
- [Changelog](CHANGELOG.md)

Architecture documents describe intended behavior and
acceptance requirements. They do not constitute evidence
that the software has implemented those requirements.

## Contributing

RetryLedger is intended to be developed openly, with
particular attention to reliability, correctness,
reproducibility and transparent engineering decisions.

See the [contribution guide](CONTRIBUTING.md) and [security policy](SECURITY.md).

## Maintainer

**Adrael Daniel Girma**

Independent software developer focused on software
architecture, CRM systems, automation engineering,
and API integration reliability.

- GitHub: [AdraYesus](https://github.com/AdraYesus)

## License

RetryLedger is licensed under the
[Apache License, Version 2.0](LICENSE).

See [NOTICE](NOTICE) for project attribution.

---

Verify before you retry.


## Repository governance

- [Contribution guidelines](CONTRIBUTING.md)
- [Code of Conduct](CODE_OF_CONDUCT.md)
- [Security policy](SECURITY.md)
- [Technical documentation](docs/index.md)
- [Project changelog](CHANGELOG.md)

The local documentation website can be built using
the installed MkDocs toolchain:

```sh
uv run --locked --no-sync mkdocs build --strict
```

The generated website is stored in `site/`.
Hosted documentation deployment remains pending.

Repository governance documents describe project requirements and contribution
procedures. The maintainer configured main-branch protection and private
vulnerability reporting during development review. Verify continued availability
before publication. No test vulnerability report was submitted.
