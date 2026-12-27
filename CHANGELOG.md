# Changelog

All notable changes to RetryLedger will be documented here.

The changelog follows the general structure of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

The project intends to use
[Semantic Versioning](https://semver.org/)
for public releases.

## [Unreleased]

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

Remote enforcement, vulnerability reporting activation,
final acceptance review, and release validation remain pending.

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

No public software release has been published.

The current development version is `0.1.0.dev0`.
