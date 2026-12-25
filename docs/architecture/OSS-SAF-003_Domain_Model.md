# OSS-SAF-003 — Domain Model

Version 1.0 | Approved 2026-12-25 | Consolidated architecture record (not verbatim). Maintainer: Adrael Daniel Girma. Implementation unverified.

## Entities and identity
Operation aggregate; OperationIntent, OperationAttempt, ReconciliationAttempt, OperationEvent, OperationClaim, RetryPolicy, ProviderReference, OutcomeEvidence, OperationResult. Operation fields: UUID, namespace, provider, provider_account, operation_type, idempotency_key, fingerprint and version, state and version, attempt/reconciliation counts, effective policy, next_action_at, created/updated/completed timestamps, correlation_id, last_error_code. Composite unique key (namespace, provider, provider_account, idempotency_key); operation_type excluded deliberately to detect conflicts. Same fingerprint returns/resumes existing operation; conflict rejected. Canonical intent includes target/type/account/payload/relevant parameters/version; excludes credentials and transient fields; preserve types, array order, missing vs null; object order irrelevant. Exact serialization pending.

## Lifecycle (all transitions guarded)
- PENDING -> EXECUTING, CANCELLED
- EXECUTING -> SUCCEEDED, UNKNOWN, RETRYABLE, FAILED
- UNKNOWN -> RECONCILING, MANUAL_REVIEW
- RECONCILING -> CONFIRMED, RETRYABLE, UNKNOWN, MANUAL_REVIEW, FAILED
- RETRYABLE -> RETRY_SCHEDULED, FAILED, CANCELLED, MANUAL_REVIEW
- RETRY_SCHEDULED -> EXECUTING, CANCELLED, MANUAL_REVIEW, FAILED
- MANUAL_REVIEW -> RECONCILING, CONFIRMED, RETRYABLE, FAILED, CANCELLED
- SUCCEEDED, CONFIRMED, FAILED, CANCELLED terminal; no automatic reopening. Success states differ by evidence provenance.

## CLR-001 — approved clarification
Persist outcome uncertainty independently of lifecycle. Distinguish verified nonexecution from safe replay with possible prior effect. At dispatch revalidate evidence, account, key, fingerprint, retention, in-flight safety and policy. Exhausted uncertain operations go to MANUAL_REVIEW; never FAILED/CANCELLED without evidence establishing the corresponding outcome. Expired lease cannot stop an external request; local fencing only prevents stale local mutation. Exact field schema and authorization contract must be settled in BUILD-002.

## Classification and recovery
Verified completion is success; 202, ambiguous 5xx, read timeout/reset, unexpected response and interrupted execution are uncertain. 401/403/429 only known nonexecution when supported by provider semantics. Verified pre-transmission failure can be nonexecution. Reconciliation MATCHED -> CONFIRMED; SAFE_TO_RETRY -> RETRYABLE; INCONCLUSIVE -> UNKNOWN or MANUAL_REVIEW; CONFLICTING/UNSUPPORTED -> MANUAL_REVIEW; TERMINAL_FAILURE -> FAILED only with proof. Evidence E1 authoritative receipt, E2 scoped retained idempotency record, E3 matched external effect, E4 unique business key and attributes conditional, E5 indirect/stale search, E6 elapsed time/assumption insufficient. Absence alone not proof.

Defaults: 3 execution attempts, 5 reconciliation attempts; 1s initial delay, multiplier 2, cap 60s, full jitter; valid Retry-After not shortened. Persist schedule. Reconciliation timing details pending. Claims: operation/claim/worker IDs, monotonic fence, claim/expiry/heartbeat times, type. Atomic claim and attempt before external call; expired in-flight -> UNKNOWN; stale commits rejected. Crash before registration permits new registration; after registration PENDING; after claim or external success before commit UNKNOWN; interrupted reconciliation UNKNOWN. Storage unavailable before request blocks; post-send failure preserves uncertainty.

Storage port: register/get, claim/renew/invalidate, atomic attempt, guarded transition/evidence/event, recoverable query, admin transitions. Tables operations, operation_intents, operation_attempts, reconciliation_attempts, operation_events, operation_claims, provider_references, schema_migrations. Evidence initially embedded. Unique per-operation sequences, foreign keys, nonnegative counters, monotonic versions/fences, one active claim; retain fence after release. Provider port execute/reconcile/capabilities; native idempotency, retention, lookup, uniqueness, consistency, async and conditional writes declared per operation. Generic HTTP cannot universally reconcile. Public API execute/get/reconcile/recover/process_due/cancel/history/close; host or optional CLI schedules. Events include registration, duplicate/conflict, claim acquired/expired, execution started/succeeded/unknown/failed, reconciliation started/completed, retry authorized/scheduled, review required, recovery started, cancellation. SDK append-only, not tamper-proof.

## Invariants
- INV-001: Persist operation before execution
- INV-002: Unique scoped identity
- INV-003: Immutable intent
- INV-004: Reject conflicting fingerprint
- INV-005: Authorized claim required
- INV-006: Persist attempt before network
- INV-007: No blind retry of unknown
- INV-008: Policy authorization required
- INV-009: Evidence for success
- INV-010: Terminal no automatic reopen
- INV-011: Atomic state and events
- INV-012: Reject stale claim mutations
- INV-013: Fail closed on critical persistence failure
- INV-014: Lease expiry is not proof of nonexecution
- INV-015: Exhausted uncertainty remains unresolved
- INV-016: No persistent credentials
- INV-017: Equivalent storage semantics
- INV-018: Manual actions cannot bypass invariants

## Approved decisions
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
