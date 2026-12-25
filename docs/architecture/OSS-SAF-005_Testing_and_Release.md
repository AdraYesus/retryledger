# OSS-SAF-005 — Testing and Release

Version 1.0 | Approved 2026-12-25 | Consolidated architecture record (not verbatim). Maintainer: Adrael Daniel Girma. Implementation unverified.

Testing layers: unit, domain, property, integration, contract, concurrency, failure injection, end-to-end, security, regression, performance, compatibility, distribution. Pytest, pytest-cov, Hypothesis, RESPX, mock, multiprocessing, subprocess, tempfile; Ruff/Mypy/pip-audit/Gitleaks/Twine/GitHub Actions. Standard suite offline and credential-free. Live sandbox opt-in; live claims require actual verification. Storage contracts reusable for PostgreSQL. Provider mock and stateful simulator mandatory; production-scale validation later.

Test canonicalization, state sequences, policy bounds, versions/fences, sensitive audit exclusions. Inject crashes before/after intent, claim, transmission, external success and outcome commit; disk exhaustion, corruption, migration, missing payload, partial completion, stale restore. Concurrency proposals: 10 competing submissions/workers, 100 independent operations, 100 repetitions; deterministic barriers. Flagship demo: simulated CRM creates one record, response lost, UNKNOWN, reconcile to CONFIRMED without second write. No universal duplicate-prevention claim.

Coverage targets critical 95%, overall 90%, mandatory acceptance and traceability 100%; line and branch reports, critical branches reviewed. P95 local overhead <=50ms proposed; document hardware, OS, Python/SQLite, durability, workload; benchmark (operations/workers) 100/1, 1000/1, 1000/5, 10000/10, 10000/20. Measure throughput, latency, memory, growth, recovery. Never weaken durability for performance.

CI: feature fast checks, PR integration/regression, main expanded, scheduled stress/security, release full matrix Ubuntu/Windows/macOS x Python 3.12/3.13/3.14. P0 critical/P1 high block release; P2 explicit acceptance; P3/P4 may defer. Defects need reproduction and regression. PEP 440 versions 0.1.0.dev1/a1/b1/rc1/0.1.0; stages optional. Build wheel/sdist, validate metadata/content, clean install, TestPyPI where practical, signed tag, authorized GitHub/PyPI publication, verify public install. Recheck package name. README, LICENSE, CONTRIBUTING, SECURITY, CHANGELOG, CODE_OF_CONDUCT, issue/PR templates, API docs, examples, limitations, roadmap. Genuine adoption only; no fabricated metrics. Sponsorship not guaranteed. Jan 6 conditional release decision; Jan 7 subscription expiry is planning constraint, never overrides gates. Scope reductions require approval.

## Release gates (all pending)
- RG-001: Original authorship and licensing
- RG-002: Mandatory MVP scope
- RG-003: All critical acceptance scenarios
- RG-004: Domain invariants
- RG-005: Coverage thresholds
- RG-006: Storage/provider contracts
- RG-007: Failure injection/concurrency
- RG-008: No P0/P1 defects
- RG-009: Dependency audit/secret scan
- RG-010: Compatibility matrix
- RG-011: Performance baseline
- RG-012: README/executable examples
- RG-013: License/contribution/security policies
- RG-014: Wheel/sdist validation
- RG-015: Clean install
- RG-016: Release notes/provenance
- RG-017: Explicit publication authorization
- RG-018: Post-publication installation verification

## Approved decisions
- TRD-001: Thirteen-layer testing architecture
- TRD-002: Requirements traceability and acceptance evidence
- TRD-003: Deterministic unit and property testing
- TRD-004: Database-independent storage contracts
- TRD-005: Provider capability and contract verification
- TRD-006: Failure injection and concurrency
- TRD-007: Isolated environments and credential-free standard tests
- TRD-008: Coverage and reproducible benchmarks
- TRD-009: Eight sequential builds
- TRD-010: Controlled execution and signed changes
- TRD-011: CI and cross-platform qualification
- TRD-012: Defect severity and release blockers
- TRD-013: Semantic versioning and eighteen release gates
- TRD-014: Controlled GitHub and PyPI distribution
- TRD-015: Documentation and genuine adoption
- TRD-016: Evidence-based sponsorship reassessment
- TRD-017: Conditional timeline and continuity
