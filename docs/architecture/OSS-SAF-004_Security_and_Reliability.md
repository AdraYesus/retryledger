# OSS-SAF-004 — Security and Reliability

Version 1.0 | Approved 2026-12-25 | Consolidated architecture record (not verbatim). Maintainer: Adrael Daniel Girma. Implementation unverified.

Host owns authentication, authorization, credentials, filesystem, encryption, deployment and actor/account binding. SDK validates transitions and evidence; not a sandbox against malicious host or DB administrator. Threats: credential exposure, duplicate writes, false reconciliation, races, stale workers, sensitive payload, malicious responses, unsafe URLs, dependency compromise, DB corruption, retry storms, unauthorized manual actions, audit manipulation, exhaustion, clock drift, migration, premature deletion, wrong account. Preliminary threat assessment, not audit.

Never persist auth tokens, passwords, cookies, private keys or secret connection strings. Runtime injection and sanitized errors. Default reference-only mode stores identity/fingerprint/state/minimized references/evidence; payload resupplied or resolver, verified fingerprint; missing/mismatch blocks. Explicit minimized payload mode subject to safe implementation and host protection. No raw response by default. Hashes not anonymous. TLS verified, no normal insecure override; SQLite not natively encrypted; host protection required. Allowlist structured logs: time/event/op/provider/attempt/state/error code/duration/correlation, no raw payloads.

Proposed bounds: namespace 128, provider 64, account/key 256 characters; payload 1 MiB, response 4 MiB, nesting 32, recovery batch 100, execution/reconciliation configured maximum 20 each. Registered endpoints, HTTPS, no redirects or transport retries, explicit timeouts, bounded response, reject URL credentials, auth only intended destination, trust_env disabled default; private network explicit trusted configuration, isolated HTTP test mode. Host egress controls needed; hostname checks alone not SSRF guarantee.

Atomic registration/claim/attempt/state/audit/schedule; SQLite FK/WAL/FULL, bounded busy timeout, parameterized queries, integrity checks. Proposed lease 120s, heartbeat 30s. Fail closed on unavailable/read-only/corrupt/full storage, audit rollback; post-send failure cannot undo effect. Bounded retries and concurrency; distributed limiter/circuit breaker deferred. Evidence must match account and operation; conflicting/multiple/stale results unresolved; partial completion manual unless safe. CLR-001 applies at dispatch. Manual inspect/history/reconcile/confirm/retry/fail/cancel guarded by evidence, actor/reason/time recorded, host authenticates.

Consistent backup/restore, no automatic deletion, explicit retention; stale restore requires write suspension pending assessment (recovery lock design pending). No zero-loss promise. Signed commits/tags, locked dependencies, audit/secret scan, pinned CI action SHAs, least privilege, no privileged untrusted PR, short-lived trusted publishing and provenance where supported. SECURITY.md private reporting; proposed best-effort acknowledgment critical 48h/high 72h/medium 7d/low 14d, not SLA. Local metrics counts and durations without sensitive/high-cardinality labels; no default telemetry. No app encryption, RBAC, tamper-proof audit, automated backup, security certification or absolute guarantees in MVP.

## Approved decisions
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
