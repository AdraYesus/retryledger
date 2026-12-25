# OSS-SAF-001 — System Architecture

Version 1.0 | Approved 2026-12-25 | Consolidated architecture record (not verbatim). Maintainer: Adrael Daniel Girma. Implementation unverified.

RetryLedger — Verify before you retry. Apache-2.0; v0.1.0; $0 mandatory infrastructure. An external write may succeed while its response is lost. Persist intent, classify uncertainty, reconcile before replay; unresolved outcomes require review.

## Architecture
Presentation: SDK and optional CLI. Application: coordinator, execution, reconciliation, recovery. Domain: operation, lifecycle, retry policy. Ports: provider, storage, audit. Infrastructure: SQLite, HTTPX, HubSpot, logging. Dependencies point inward; external calls through provider ports. No mandatory service, distributed orchestration or AI decision engine.

Components ARC-001–014 respectively: SDK, coordinator, ledger, state machine, execution, classifier, reconciliation, retry policy, provider adapters, storage, audit, recovery, configuration, CLI.

Objectives: prevent unnecessary duplicate operations, durable restart recovery, ambiguity detection, evidence matching, controlled replay, traceable history, provider-specific strategies, framework independence, no mandatory cloud, extensibility. Risks: duplicate effects, false reconciliation, races, crashes, sensitive data, SQLite contention, provider changes, scope, adoption, naming. No external exactly-once guarantee.

## Approved decisions
- ADR-001: Embeddable Python SDK
- ADR-002: Ports and adapters with dependency inversion
- ADR-003: Persistent operation ledger
- ADR-004: Deterministic guarded state machine
- ADR-005: Provider-aware reconciliation
- ADR-006: SQLite initial storage
- ADR-007: Framework independence
- ADR-008: Generic HTTP and HubSpot adapters
- ADR-009: No mandatory cloud
- ADR-010: No universal exactly-once guarantee
