# Contributing to RetryLedger

Thank you for your interest in RetryLedger.

RetryLedger is being developed as an open-source Python SDK
for durable operation tracking, safe API retries, and
evidence-driven reconciliation.

The project prioritizes correctness, reliability, security,
and transparent engineering decisions.

## Development status

RetryLedger 0.1.0.dev1 is a public pre-alpha preview for offline
evaluation with synthetic data and simulated providers only.

Architecture documents describe intended behavior and
acceptance requirements. They do not establish that the
software has implemented or validated those requirements.

Discuss substantial changes before investing significant
time in their implementation.

## Ways to contribute

Contributions may include:

- Reproducible bug reports.
- Documentation improvements.
- Architecture and reliability discussions.
- Test cases and failure scenarios.
- Security and data protection improvements.
- Provider integration proposals.
- Implementation improvements.
- Performance measurements with reproducible evidence.

Contributors are expected to follow the
[Code of Conduct](CODE_OF_CONDUCT.md).

## Reporting issues

A useful issue should describe:

- The problem and its operational impact.
- Expected and observed behavior.
- Relevant environment and dependency versions.
- Minimal reproducible steps or a synthetic example.
- Relevant sanitized logs or error messages.
- Known limitations or unresolved questions.

Do not include credentials, customer records, personal
information, production payloads, or confidential data.

Security vulnerabilities must not be reported through
public issues or pull requests.

Follow the private reporting procedure described in
[SECURITY.md](SECURITY.md). Private vulnerability
reporting availability remains subject to verification.

## Proposing changes

Small documentation corrections and focused bug fixes
may be proposed directly.

Changes affecting public interfaces, persistent data,
operation identity, lifecycle transitions, retry safety,
provider contracts, or security boundaries should be
discussed with the maintainer before implementation.

Significant architectural changes require documented
rationale and review of affected decisions, invariants,
acceptance requirements, and compatibility implications.

## Development environment

The target Python versions are 3.12, 3.13, and 3.14.

To evaluate the published package in a separate virtual environment,
follow the [README quickstart](README.md#try-a-lost-response-without-cloning-the-repository).
Check the SQLite version linked to Python before running the demo or tests.
Use SQLite 3.51.3 or newer, or the 3.44.6 or 3.50.7 backport.

To contribute from a checkout, prepare the locked environment with uv.
The following command installs dependencies and leaves the project
uninstalled so the tests can explicitly use the source tree.

```sh
uv sync --locked --all-groups --all-extras --no-install-project
```

Do not regenerate the dependency lockfile unless the
change explicitly requires dependency modifications.

## Branch strategy

Use focused topic branches rather than developing
unreviewed changes directly on the main branch.

Recommended branch prefixes:

- `feat/` for new capabilities.
- `fix/` for defect corrections.
- `docs/` for documentation.
- `test/` for test improvements.
- `refactor/` for internal restructuring.
- `chore/` for maintenance.

Keep changes small enough to review and validate.

Do not force-push shared branches or rewrite published
history without explicit authorization.

## Engineering standards

Follow the repository configuration and documented
engineering requirements.

- Use explicit type annotations.
- Maintain clear module responsibilities.
- Keep domain logic independent of infrastructure.
- Prefer deterministic and testable behavior.
- Use structured and sanitized error reporting.
- Preserve backward compatibility where applicable.
- Document meaningful public interfaces.
- Avoid unnecessary dependencies and abstractions.

Do not silently weaken approved reliability or security
requirements to simplify an implementation.

## Reliability requirements

Changes must preserve the applicable architecture
invariants and acceptance requirements.

In particular:

- Persist operation intent before external execution.
- Preserve immutable operation identity.
- Reject conflicting submissions.
- Never blindly retry an ambiguous external operation.
- Require applicable evidence and policy authorization.
- Preserve outcome uncertainty independently of lifecycle.
- Reject stale local ownership and state transitions.
- Do not treat lease expiration as proof of nonexecution.
- Keep critical persistence failures fail-closed.
- Do not silently bypass manual review requirements.
- Never persist authentication credentials.

Local transaction guarantees do not establish universal
exactly-once execution across external systems.

Review the relevant architecture and quality documents
before modifying reliability-sensitive components.

## Testing requirements

Every behavioral change should include appropriate tests.

Depending on the change, validation may include:

- Unit and property-based tests.
- Storage and provider contract tests.
- Integration and regression tests.
- Concurrency and failure-injection tests.
- Security and resource-boundary tests.
- Compatibility and distribution tests.

Tests must use synthetic data and isolated resources.

Live external services must not be contacted by default.
Live integration tests require explicit authorization,
appropriate credentials, and an isolated test account.

A passing test must not be represented as evidence for
behavior outside its actual validation scope.

## Local quality checks

Run applicable checks using the locked environment.

```sh
uv run --locked --no-sync ruff check src tests examples benchmarks
uv run --locked --no-sync ruff format --check src tests examples benchmarks
uv run --locked --no-sync mypy --strict src/retryledger
uv run --locked --no-sync pytest tests -o pythonpath=src --cov=retryledger --cov-branch --cov-report=term-missing --cov-fail-under=95
uv run --locked --no-sync mkdocs build --strict
```

Coverage and release acceptance thresholds are defined
in the project architecture and quality documentation.

## Commit standards

Use clear commit messages following the general
Conventional Commits structure:

```text
type(scope): concise description
```

Examples:

```text
feat(domain): introduce immutable operation identity
fix(storage): reject stale fencing tokens
test(recovery): cover interrupted execution
docs(architecture): clarify uncertainty preservation
```

Commits accepted into protected integration history
must satisfy the project's signature verification policy.

Configure an appropriate Git signing method before
submitting changes for integration.

Do not include credentials, local databases, generated
artifacts, unrelated changes, or private configuration
in commits.

## Pull requests

A pull request should include:

- A concise description of the change.
- The problem or issue being addressed.
- Implementation rationale.
- Affected architecture decisions or requirements.
- Test and validation evidence.
- Security and compatibility implications.
- Known limitations and deferred work.

The maintainer may request revisions, additional tests,
or architectural clarification before integration.

Automated checks are necessary where applicable, but
they do not replace engineering review.

## AI-assisted contributions

AI-assisted development is permitted.

Contributors remain responsible for the correctness,
security, originality, licensing, and maintainability
of every submitted change.

Do not submit generated code that has not been reviewed
and appropriately tested.

Disclose material AI assistance when it affects review,
provenance, or confidence in the submitted work.

Never provide confidential project data, credentials,
or unauthorized third-party materials to AI services.

## Contribution licensing

By intentionally submitting a contribution for inclusion
in RetryLedger, you agree that the contribution is
provided under the Apache License, Version 2.0, unless
explicitly stated otherwise and accepted by the maintainer.

Contributors retain applicable copyright ownership.

Submit only material that you have the right to contribute.

Identify third-party material and preserve applicable
license and attribution requirements.

The project does not currently require a separate
Contributor License Agreement or copyright assignment.

See [LICENSE](LICENSE) and [NOTICE](NOTICE).

## Review and integration authority

The project maintainer is responsible for accepting,
rejecting, or requesting changes to contributions.

Acceptance depends on engineering quality, architecture
alignment, security, licensing, and available maintenance
capacity.

A submitted contribution does not guarantee integration
or a particular review timeline.

Release publication requires separate approval and
completion of applicable release gates.

## Engineering references

- [System architecture](docs/architecture/OSS-SAF-001_System_Architecture.md)
- [Domain model](docs/architecture/OSS-SAF-003_Domain_Model.md)
- [Security and reliability](docs/architecture/OSS-SAF-004_Security_and_Reliability.md)
- [Testing and release strategy](docs/architecture/OSS-SAF-005_Testing_and_Release.md)
- [Architecture decisions](docs/decisions/decision-register.md)
- [Requirements traceability](docs/quality/requirements-traceability.md)
- [Engineering build protocol](docs/development/build-protocol.md)

Verify before you retry.
