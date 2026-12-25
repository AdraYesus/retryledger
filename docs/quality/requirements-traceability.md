# Acceptance baseline

All pending; scenario descriptions are consolidated. Test paths, requirement links and evidence must be populated during builds.

## DOM

| ID | Scenario | Status |
|---|---|---|
| DOM-QA-001 | New operation | Pending |
| DOM-QA-002 | Identical duplicate | Pending |
| DOM-QA-003 | Conflicting intent | Pending |
| DOM-QA-004 | Separate accounts | Pending |
| DOM-QA-005 | Concurrent registration | Pending |
| DOM-QA-006 | Concurrent claims | Pending |
| DOM-QA-007 | Timeout after success | Pending |
| DOM-QA-008 | Verified nonexecution | Pending |
| DOM-QA-009 | Inconclusive lookup | Pending |
| DOM-QA-010 | Expired lease | Pending |
| DOM-QA-011 | Stale worker | Pending |
| DOM-QA-012 | Invalid transition | Pending |
| DOM-QA-013 | Exhausted known failure | Pending |
| DOM-QA-014 | Exhausted uncertainty | Pending |
| DOM-QA-015 | Persistence failure before request | Pending |
| DOM-QA-016 | Restart | Pending |
| DOM-QA-017 | Canonical object order | Pending |
| DOM-QA-018 | Different payload | Pending |
| DOM-QA-019 | Eventual consistency | Pending |
| DOM-QA-020 | Unsafe cancellation | Pending |
| DOM-QA-021 | Atomic audit/state | Pending |
| DOM-QA-022 | Unsupported provider | Pending |
| DOM-QA-023 | Expired in-flight lease | Pending |
| DOM-QA-024 | Persisted scheduling | Pending |
| DOM-QA-025 | Terminal resubmission | Pending |

## SEC

| ID | Scenario | Status |
|---|---|---|
| SEC-QA-001 | Credentials never persisted | Pending |
| SEC-QA-002 | Sanitized exception | Pending |
| SEC-QA-003 | Reference payload absent | Pending |
| SEC-QA-004 | Recovered mismatch blocked | Pending |
| SEC-QA-005 | Invalid identity rejected | Pending |
| SEC-QA-006 | Oversized input | Pending |
| SEC-QA-007 | Nested JSON | Pending |
| SEC-QA-008 | SQL injection | Pending |
| SEC-QA-009 | Invalid TLS | Pending |
| SEC-QA-010 | Unauthorized destination | Pending |
| SEC-QA-011 | Redirect not followed | Pending |
| SEC-QA-012 | Account mismatch | Pending |
| SEC-QA-013 | Malformed response classified | Pending |
| SEC-QA-014 | Invalid transition | Pending |
| SEC-QA-015 | Unsafe manual retry | Pending |
| SEC-QA-016 | Sensitive audit sanitized/rejected | Pending |
| SEC-QA-017 | Dependency audit | Pending |
| SEC-QA-018 | Secret scan | Pending |
| SEC-QA-019 | Untrusted CI no privileged secrets | Pending |
| SEC-QA-020 | Response size | Pending |

## REL

| ID | Scenario | Status |
|---|---|---|
| REL-QA-001 | Concurrent registration | Pending |
| REL-QA-002 | Concurrent claims | Pending |
| REL-QA-003 | Stale commit | Pending |
| REL-QA-004 | Expired in-flight no blind replacement | Pending |
| REL-QA-005 | Crash before external conservative | Pending |
| REL-QA-006 | After success reconcile | Pending |
| REL-QA-007 | DB unavailable before no write | Pending |
| REL-QA-008 | DB failure after uncertainty | Pending |
| REL-QA-009 | Disk exhaustion suspend | Pending |
| REL-QA-010 | Audit rollback | Pending |
| REL-QA-011 | Retry storm bounded | Pending |
| REL-QA-012 | Retry-After minimum | Pending |
| REL-QA-013 | Stale reconciliation no unsafe retry | Pending |
| REL-QA-014 | Restart schedule | Pending |
| REL-QA-015 | Backup/restore snapshot | Pending |
| REL-QA-016 | Outdated restore suspend | Pending |
| REL-QA-017 | Migration failure block | Pending |
| REL-QA-018 | Clock backwards no premature retry | Pending |
| REL-QA-019 | Missing payload block | Pending |
| REL-QA-020 | Partial completion unresolved | Pending |

## CLR-001 supplemental tests
- Safe replay does not erase uncertainty.
- Expired authorization blocks dispatch.
- Exhausted uncertain replay cannot fail or cancel.
- Stale worker cannot commit; external effect may still occur.
- Account/key/payload mismatch blocks replay.

Trace all INV-001–018 and mandatory decisions to actual tests before release.
