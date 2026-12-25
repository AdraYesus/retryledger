# OSS-SAF-002 — Technology Stack

Version 1.0 | Approved 2026-12-25 | Consolidated architecture record (not verbatim). Maintainer: Adrael Daniel Girma. Implementation unverified.

Python 3.12/3.13/3.14 target; primary development 3.14 subject to validation. Sync first. Standard library domain; HTTPX and Pydantic runtime; optional Typer. No mandatory ORM, Redis, Celery or web framework. SQLite WAL on local filesystem, foreign keys per connection, FULL synchronous, bounded busy timeout, explicit transactions and versioned SQL migrations. Never hold DB transaction across HTTP. PostgreSQL future optional adapter must satisfy same storage contracts.

HTTPX pooling, verified TLS, explicit connect/read/write/pool timeouts; redirects and transport retries disabled. UTC aware timestamps, injectable clocks, monotonic elapsed time, UUID IDs, SHA-256 canonical fingerprint. Typed public API; PEP8/257, 100-column target, UTF-8 LF, four spaces. Exception hierarchy: RetryLedgerError, ConfigurationError, ValidationError, StorageError (Unavailable/Integrity), OperationError (Conflict/InvalidStateTransition), ProviderError (Authentication/Protocol), ReconciliationError, RecoveryError. Ambiguous outcome is persisted, not merely thrown away as exception.

uv.lock, pyproject.toml, Hatchling, Ruff, strict Mypy, Pytest, pytest-cov, Hypothesis, RESPX, pip-audit, Gitleaks, MkDocs, Twine. Versions and compatibility unverified. Git main and feature/fix/docs/test/chore branches; Conventional Commits; local SSH signing, signed tags, no unapproved pushes. CI: locked dependencies, lint, types, tests, coverage, security, distributions, clean install. Nine release OS/Python combinations. Targets critical coverage 95%, overall 90%, mandatory acceptance 100%, no known high/critical vulnerabilities; P95 local overhead <=50 ms under documented baseline. Trusted Publishing and attestations where available. No mandatory server or domain. Async, PostgreSQL, distributed coordination and hosted services deferred.

## Approved decisions
- TDR-001: Python 3.12+ sync-first
- TDR-002: SQLite durable storage; database-agnostic port; PostgreSQL optional later
- TDR-003: HTTPX transport
- TDR-004: Dataclasses, protocols and Pydantic boundaries
- TDR-005: Optional Typer CLI
- TDR-006: uv, isolated venv, Hatchling and pyproject
- TDR-007: Ruff and strict Mypy
- TDR-008: Pytest, Hypothesis, RESPX and coverage
- TDR-009: GitHub Actions
- TDR-010: Repository-specific SSH signing
- TDR-011: PyPI and Apache-2.0
- TDR-012: Zero mandatory infrastructure cost
