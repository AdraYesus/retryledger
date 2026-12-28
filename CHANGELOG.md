# Changelog

All notable changes to RetryLedger will be documented here.

The changelog follows the general structure of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

The project intends to use
[Semantic Versioning](https://semver.org/)
for public releases.

## [0.1.0.dev1] — pre-alpha

### Evaluation scope

- Synchronous SDK, local SQLite, generic correlated HTTPS POST receipts and
  scoped HubSpot contact creation/reconciliation, with optional CLI.
- Offline mock examples only; live provider operation and production-scale
  safety have not been qualified. Reference-only persistence and host-authorized
  cancellation are supported; broader manual resolution and opt-in payload
  storage are deferred for this preview.
- SQLite WAL and FULL durability are retained. Concurrent p95 latency missed
  the proposed 50 ms target in the post-fix diagnostic; no experimental batching
  or writer optimization was adopted. See the qualification document for limits.
- Material AI assistance contributed to implementation, test design,
  documentation and qualification tooling; maintainer review is required.

### SQLite recovery

- Guard local writes and dispatch checks across processes after a storage failure.
- Require offline provisioning for existing ledgers without a companion guard.
  All writers must upgrade together. The SQLite v1 schema is unchanged.



### Repository governance infrastructure

- Established repository exclusion and line-ending policies.
- Established Apache-2.0 licensing and project attribution.
- Added contribution and community conduct policies.
- Added responsible vulnerability disclosure policy.
- Added structured GitHub issue forms and pull request template.
- Established MkDocs documentation and strict build validation.
- Added NOTICE to the intended distribution license metadata.

The maintainer configured branch protection and private reporting during
development review. Final candidate qualification and publication authorization
remain separate.

### Added

- Initial system architecture documentation.
- Technology stack and engineering standards.
- Domain model and operation lifecycle design.
- Security and reliability architecture.
- Testing and release strategy.
- Architecture decision register.
- Requirements traceability documentation.
- Engineering build protocol and project roadmap.
- Initial Python package and test directory structure.
- Python project metadata and dependency groups.
- Reproducible dependency lockfile.
- Repository engineering standards.
- Apache-2.0 license and project attribution.
- Initial README and changelog.

### Development validation

- Python 3.14.11 development environment initialized on Windows.
- Locked development dependencies installed and checked.
- Preliminary dependency smoke tests completed.
- Preliminary Ruff and Mypy checks completed against
  the initial empty package structure.

### Implemented on local feature branches

- Scoped identities, immutable operation history and bounded retries.
- Durable SQLite ledger, fenced claims and recovery after lost responses.
- Generic HTTP receipts and HubSpot contact lookups with mock providers.
- Synchronous client, guarded cancellation, inspection commands and offline examples.

### Pending

- Release qualification, dependency and secret audits, compatibility and distribution evidence.
- Runtime SQLite review, concurrency latency and explicit maintainer approval.

No production-supported release is claimed. See the release tags and package
index for actual publication status.

The development version is `0.1.0.dev1`.
