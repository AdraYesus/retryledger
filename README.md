# RetryLedger

**Verify before you retry.**

A durable Python SDK for safe API retries, operation tracking,
and evidence-driven reconciliation.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Status: Pre-alpha](https://img.shields.io/badge/status-pre--alpha-lightgrey.svg)
![Python target: 3.12-3.14](https://img.shields.io/badge/python%20target-3.12--3.14-blue.svg)

> **Development status:** RetryLedger is currently in pre-alpha
> development. The repository contains architecture documentation
> and engineering foundations. The SDK is not yet implemented
> or ready for production use.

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

RetryLedger is being designed to persist operation intent,
track execution attempts, classify uncertain outcomes, and
reconcile external evidence before authorizing another attempt.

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

This diagram represents the intended architecture rather than
currently implemented behavior.

## Planned capabilities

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

SQLite is the initial planned persistence backend. PostgreSQL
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

## Intended integrations

The initial provider strategy includes:

- A generic HTTP adapter with explicit reconciliation behavior.
- A HubSpot adapter for selected CRM operations.

These integrations are planned and are not currently available.

Additional providers may be introduced after the underlying
contracts and initial adapters have been validated.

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

The initial development environment uses Python 3.14.11
on Windows. Cross-platform compatibility remains unverified.

## Development status

| Milestone | Status |
| --- | --- |
| System architecture | Documented |
| Repository initialization | In progress |
| Domain implementation | Planned |
| Durable storage | Planned |
| Execution engine | Planned |
| Reconciliation engine | Planned |
| Provider adapters | Planned |
| Functional and reliability validation | Planned |
| Public package release | Not released |

The current development version is `0.1.0.dev0`.

RetryLedger has not been published as an installable public
package. Installation and usage examples will be provided
when the relevant functionality has been implemented and
validated.

## Development setup

The development toolchain uses Git, Python and uv.

For an authorized checkout of the repository, dependencies
can be installed from the committed lockfile once the
repository foundation has been published:

```sh
uv sync --locked --all-groups --all-extras --no-install-project
```

This command installs the development dependencies without
installing RetryLedger itself.

Package installation and functional test instructions will
be added as implementation progresses.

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

Contribution guidelines and security reporting procedures
are being established before the initial implementation
is published.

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

Repository governance documents describe project
requirements and contribution procedures. Remote
enforcement and security reporting availability
remain subject to verification.
