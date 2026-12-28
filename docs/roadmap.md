# Roadmap

RetryLedger [0.1.0.dev1](https://github.com/AdraYesus/retryledger/releases/tag/v0.1.0.dev1)
was published on December 28, 2026 as a public pre-alpha preview.
Use the [PyPI package](https://pypi.org/project/retryledger/0.1.0.dev1/)
for offline evaluation with synthetic data and simulated providers only.

## Engineering milestones

- BUILD-001: Engineering foundation — local checkpoint accepted
- BUILD-002: Core domain — local checkpoint accepted
- BUILD-003: Persistent ledger — local checkpoint accepted
- BUILD-004: Execution engine — local checkpoint accepted
- BUILD-005: Reconciliation and recovery — local checkpoint accepted
- BUILD-006: Provider adapters — local checkpoint accepted
- BUILD-007: Developer tooling — local checkpoint accepted
- BUILD-008: Release qualification — public pre-alpha preview published

## Open performance requirement

All five Windows mock workloads missed the proposed 50 ms p95 target.
The maintainer accepted this limitation for 0.1.0.dev1 only. RG-011 remains
open. Future releases require their own qualification evidence.
See the [qualification record](quality/qualification.md) for the test scope
and known limitations.
