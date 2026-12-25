# Decision register

69 approved decisions; consolidated wording. CLR-001 separately authorized.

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

- DDR-001: Operation aggregate root
- DDR-002: Composite identity and immutable fingerprint
- DDR-003: Eleven lifecycle states
- DDR-004: Guarded transition matrix
- DDR-005: Evidence-based outcome classification
- DDR-006: Provider-aware reconciliation and conservative uncertainty
- DDR-007: Bounded retry, backoff and jitter
- DDR-008: Claims, leases and fencing
- DDR-009: Crash recovery and fail closed
- DDR-010: Transactional storage contract
- DDR-011: Append-only SDK events
- DDR-012: Eighteen invariants
- DDR-013: Twenty-five domain acceptance scenarios
- DDR-014: Explicit guarantee boundaries

- SRD-001: Defense in depth and host trust boundary
- SRD-002: No persistent credentials
- SRD-003: Reference-only default
- SRD-004: Explicit minimized payload persistence
- SRD-005: TLS and host storage protection
- SRD-006: Allowlist logging
- SRD-007: Validation and resource bounds
- SRD-008: Controlled outbound requests
- SRD-009: Transactional persistence and fail closed
- SRD-010: Claims, leases and fencing
- SRD-011: Evidence and bounded retry
- SRD-012: Guarded manual actions and host authorization
- SRD-013: Backup, retention and disaster recovery
- SRD-014: Signed source and supply chain
- SRD-015: Vulnerability disclosure and local observability
- SRD-016: Forty acceptance scenarios and guarantee boundaries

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

CLR-001: preserve uncertainty independently of lifecycle; revalidate safe replay at dispatch; exhausted uncertainty requires manual review. See SAF-003.
