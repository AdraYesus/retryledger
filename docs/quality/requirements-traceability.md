# Acceptance baseline

Each reference identifies a test file and method. A mapping identifies evidence to review. Final acceptance requires run results, scope review and resolution of open items.

## DOM

| ID | Scenario | Evidence to review |
|---|---|---|
| DOM-QA-001 | New operation | `tests/contract/storage/test_ledger.py::test_registration_duplicate_and_conflict` |
| DOM-QA-002 | Identical duplicate | `tests/integration/application/test_execution_engine.py::test_terminal_duplicate_and_conflicting_payload` |
| DOM-QA-003 | Conflicting intent | `tests/unit/identity/test_identity.py::test_same_key_conflicts` |
| DOM-QA-004 | Separate accounts | `tests/contract/storage/test_ledger.py::test_binary_scope_and_bound_parameters` |
| DOM-QA-005 | Concurrent registration | `tests/concurrency/test_sqlite_races.py::test_one_registration_and_one_claim` |
| DOM-QA-006 | Concurrent claims | `tests/integration/application/test_execution_engine.py::test_ten_competing_submissions` |
| DOM-QA-007 | Timeout after success | `tests/integration/providers/test_provider_adapters.py::test_hubspot_lost_response_then_batch_lookup_after_restart` |
| DOM-QA-008 | Verified nonexecution | `tests/unit/domain/test_operation.py::test_verified_nonexecution` |
| DOM-QA-009 | Inconclusive lookup | `tests/unit/domain/test_operation.py::test_weak_observations_remain_unknown` |
| DOM-QA-010 | Expired lease | `tests/unit/domain/test_operation.py::test_expired_claim_and_late_success` |
| DOM-QA-011 | Stale worker | `tests/integration/application/test_execution_engine.py::test_stale_worker_returns_current_snapshot` |
| DOM-QA-012 | Invalid transition | `tests/unit/domain/test_lifecycle.py::test_matrix` |
| DOM-QA-013 | Exhausted known failure | `tests/unit/domain/test_retry_operation.py::test_exhaustion_with_verified_nonexecution` |
| DOM-QA-014 | Exhausted uncertainty | `tests/unit/domain/test_retry_operation.py::test_exhaustion_with_uncertain_effect` |
| DOM-QA-015 | Persistence failure before request | `tests/integration/application/test_execution_engine.py::test_failed_pre_dispatch_guard_never_sends` |
| DOM-QA-016 | Restart | `tests/integration/tooling/test_tooling.py::test_restart_and_duplicate` |
| DOM-QA-017 | Canonical object order | `tests/e2e/test_release.py::test_generated_nested_order_invariance` |
| DOM-QA-018 | Different payload | `tests/unit/domain/test_retry_operation.py::test_retry_recomputes_business_fingerprint` |
| DOM-QA-019 | Eventual consistency | `tests/integration/application/test_recovery_engine.py::test_consistency_lag_then_authoritative_match` |
| DOM-QA-020 | Unsafe cancellation | `tests/integration/tooling/test_tooling.py::test_uncertainty_cannot_be_cancelled` |
| DOM-QA-021 | Atomic audit/state | `tests/failure_injection/test_sqlite_failures.py::test_registration_audit_failure_rolls_back_every_row` |
| DOM-QA-022 | Unsupported provider | `tests/integration/application/test_recovery_engine.py::test_unsupported_provider_never_contacts_external_service` |
| DOM-QA-023 | Expired in-flight lease | `tests/integration/application/test_execution_engine.py::test_worker_loses_lease_during_send` |
| DOM-QA-024 | Persisted scheduling | `tests/contract/storage/test_ledger.py::test_schedule_survives_without_resampling` |
| DOM-QA-025 | Terminal resubmission | `tests/contract/storage/test_ledger.py::test_completion_reopens_without_another_execution` |

## SEC

| ID | Scenario | Evidence to review |
|---|---|---|
| SEC-QA-001 | Credentials never persisted | `tests/integration/providers/test_provider_adapters.py::test_generic_success_and_duplicate` |
| SEC-QA-002 | Sanitized exception | `tests/integration/application/test_recovery_engine.py::test_timeout_is_sanitized_and_backed_off` |
| SEC-QA-003 | Reference payload absent | `tests/integration/storage/test_sqlite_files.py::test_no_payload_or_parameters_in_database_or_wal` |
| SEC-QA-004 | Recovered mismatch blocked | `tests/integration/tooling/test_tooling.py::test_retry_needs_fresh_inputs_and_an_explicit_dispatch` |
| SEC-QA-005 | Invalid identity rejected | `tests/unit/identity/test_identity.py::test_identity_boundaries` |
| SEC-QA-006 | Oversized input | `tests/unit/identity/test_identity.py::test_resource_bounds` |
| SEC-QA-007 | Nested JSON | `tests/unit/identity/test_identity.py::test_depth_and_cycles` |
| SEC-QA-008 | SQL injection | `tests/contract/storage/test_ledger.py::test_binary_scope_and_bound_parameters` |
| SEC-QA-009 | Invalid TLS | `tests/e2e/test_release.py::test_certificate_failure_never_replays` |
| SEC-QA-010 | Unauthorized destination | `tests/integration/providers/test_provider_adapters.py::test_restricted_endpoints` |
| SEC-QA-011 | Redirect not followed | `tests/integration/providers/test_provider_adapters.py::test_no_redirect_or_cookie_reuse` |
| SEC-QA-012 | Account mismatch | `tests/integration/tooling/test_tooling.py::test_cross_scope_access_and_recovery_are_blocked` |
| SEC-QA-013 | Malformed response classified | `tests/integration/providers/test_provider_adapters.py::test_untrusted_response_shapes_and_statuses` |
| SEC-QA-014 | Invalid transition | `tests/unit/domain/test_lifecycle.py::test_matrix` |
| SEC-QA-015 | Unsafe manual retry | `tests/unit/domain/test_retry_operation.py::test_reject_early_repeated_or_unapproved_execution` |
| SEC-QA-016 | Sensitive audit sanitized/rejected | `tests/integration/tooling/test_tooling.py::test_cli_reports_redacted_state_and_events` |
| SEC-QA-017 | Dependency audit | Open · pip-audit results |
| SEC-QA-018 | Secret scan | Open · Gitleaks history and candidate |
| SEC-QA-019 | Untrusted CI no privileged secrets | Open · CI permissions and hosted run |
| SEC-QA-020 | Response size | `tests/integration/providers/test_provider_adapters.py::test_untrusted_response_shapes_and_statuses` |

## REL

| ID | Scenario | Evidence to review |
|---|---|---|
| REL-QA-001 | Concurrent registration | `tests/concurrency/test_sqlite_races.py::test_process_registration` |
| REL-QA-002 | Concurrent claims | `tests/concurrency/test_sqlite_races.py::test_one_registration_and_one_claim` |
| REL-QA-003 | Stale commit | `tests/unit/domain/test_retry_operation.py::test_previous_worker_cannot_dispatch_or_commit_after_renewal` |
| REL-QA-004 | Expired in-flight no blind replacement | `tests/integration/application/test_execution_engine.py::test_worker_loses_lease_during_send` |
| REL-QA-005 | Crash before external conservative | `tests/contract/storage/test_ledger.py::test_interruptions_remain_unknown_and_preserve_fences` |
| REL-QA-006 | After success reconcile | `tests/integration/application/test_recovery_engine.py::test_crash_between_external_success_and_local_finish` |
| REL-QA-007 | DB unavailable before no write | `tests/integration/application/test_execution_engine.py::test_failed_pre_dispatch_guard_never_sends` |
| REL-QA-008 | DB failure after uncertainty | `tests/integration/application/test_execution_engine.py::test_storage_failure_after_write` |
| REL-QA-009 | Disk exhaustion suspend | `tests/failure_injection/test_sqlite_failures.py::test_full_database_rolls_back_registration` |
| REL-QA-010 | Audit rollback | `tests/failure_injection/test_sqlite_failures.py::test_registration_audit_failure_rolls_back_every_row` |
| REL-QA-011 | Retry storm bounded | `tests/integration/providers/test_provider_adapters.py::test_concurrent_local_cooldown` |
| REL-QA-012 | Retry-After minimum | `tests/integration/application/test_execution_engine.py::test_retry_floor_restart_and_fresh_binding_at_each_step` |
| REL-QA-013 | Stale reconciliation no unsafe retry | `tests/integration/application/test_recovery_engine.py::test_recovery_does_not_accept_a_late_result` |
| REL-QA-014 | Restart schedule | `tests/contract/storage/test_ledger.py::test_schedule_survives_without_resampling` |
| REL-QA-015 | Backup/restore snapshot | `tests/e2e/test_release.py::test_backup_snapshot` |
| REL-QA-016 | Outdated restore suspend | `tests/e2e/test_release.py::test_stale_restore_blocks_missing_write_after_reopen` |
| REL-QA-017 | Migration failure block | `tests/failure_injection/test_sqlite_failures.py::test_migration_is_atomic_and_never_automatically_recreated` |
| REL-QA-018 | Clock backwards no premature retry | `tests/integration/application/test_recovery_engine.py::test_lookup_floor_survives_restart_and_clock_regression` |
| REL-QA-019 | Missing payload block | `tests/integration/application/test_execution_engine.py::test_missing_or_incorrect_resolution_keeps_pending` |
| REL-QA-020 | Partial completion unresolved | `tests/integration/application/test_recovery_engine.py::test_partial_or_conflicting_and_duplicate_matches` |

## CLR-001 supplemental tests
- Safe replay does not erase uncertainty.
- Expired authorization blocks dispatch.
- Exhausted uncertain replay cannot fail or cancel.
- Stale worker cannot commit; external effect may still occur.
- Account/key/payload mismatch blocks replay.


## Invariants and clarification evidence

| ID | Evidence to review |
|---|---|
| INV-001 | `tests/integration/application/test_execution_engine.py::test_durable_before_call_and_no_open_writer` |
| INV-002 | `tests/unit/identity/test_identity.py::test_scoped_identity` |
| INV-003 | `tests/unit/domain/test_operation.py::test_immutable_history` |
| INV-004 | `tests/unit/identity/test_identity.py::test_same_key_conflicts` |
| INV-005 | `tests/contract/storage/test_ledger.py::test_dispatch_reloads_the_authoritative_lease` |
| INV-006 | `tests/integration/application/test_execution_engine.py::test_durable_before_call_and_no_open_writer` |
| INV-007 | `tests/unit/domain/test_operation.py::test_unknown_cannot_be_replayed` |
| INV-008 | `tests/integration/application/test_recovery_engine.py::test_provider_and_policy_must_both_allow_protection` |
| INV-009 | `tests/integration/application/test_execution_engine.py::test_status_alone_never_authorizes` |
| INV-010 | `tests/unit/domain/test_operation.py::test_terminal_operations_do_not_reopen` |
| INV-011 | `tests/failure_injection/test_sqlite_failures.py::test_registration_audit_failure_rolls_back_every_row` |
| INV-012 | `tests/integration/application/test_execution_engine.py::test_stale_worker_returns_current_snapshot` |
| INV-013 | `tests/integration/application/test_execution_engine.py::test_storage_failure_after_write` |
| INV-014 | `tests/unit/domain/test_operation.py::test_expired_claim_and_late_success` |
| INV-015 | `tests/unit/domain/test_retry_operation.py::test_protected_final_replay_cannot_be_failed_or_cancelled` |
| INV-016 | `tests/integration/providers/test_provider_adapters.py::test_generic_success_and_duplicate` |
| INV-017 | `tests/contract/storage/test_ledger.py::test_registration_duplicate_and_conflict` |
| INV-018 | `tests/integration/tooling/test_tooling.py::test_stale_approval_cannot_replace_concurrent_schedule` |
| CLR-001-001 | `tests/integration/application/test_execution_engine.py::test_protected_replay_cannot_settle_prior_uncertainty` |
| CLR-001-002 | `tests/integration/application/test_execution_engine.py::test_retention_boundary_blocks_send` |
| CLR-001-003 | `tests/unit/domain/test_retry_operation.py::test_protected_final_replay_cannot_be_failed_or_cancelled` |
| CLR-001-004 | `tests/unit/domain/test_retry_operation.py::test_previous_worker_cannot_dispatch_or_commit_after_renewal` |
| CLR-001-005 | `tests/unit/domain/test_retry_operation.py::test_retry_recomputes_business_fingerprint` |

### Scope limits

- SEC-QA-009 injects a simulated certificate failure. A separate transport test checks TLS configuration.
- REL-QA-009 covers rollback, persistent write blocking and explicit recovery after
  SQLite page exhaustion. Review the commit-boundary, concurrent writer, lookup and
  post-send tests as well. Physical disk exhaustion and host recovery need separate assessment.
- REL-QA-015 and 016 use SQLite backup and explicit host suspension before workers start. Automatic restore detection is outside this test.
- INV-003 is also supported by the direct intent checks test_frozen and
  test_reference_only in tests/unit/domain/test_evidence.py.
- INV-017 currently has one storage implementation. Reuse the contract suite for future backends.
- Review the decision register with this matrix before release. No automatic acceptance follows from line coverage.
