# Security Policy

RetryLedger is being developed as a Python SDK for
durable operation tracking, safe API retries, and
evidence-driven reconciliation.

Security and reliability are closely related within
the project. Incorrect outcome classification, unsafe
retries, and compromised operation identity can cause
unintended external side effects.

## Supported versions

RetryLedger is currently in pre-alpha development.

| Version | Status | Security support |
| --- | --- | --- |
| 0.1.0.dev1 | Pre-alpha evaluation | Best-effort review |
| Stable releases | Not available | Not established |

No production-supported version has been released.

The project does not currently provide a contractual
security maintenance period, enterprise support
agreement, or guaranteed remediation timeline.

Supported release versions will be documented when
public software releases become available.

## Reporting a vulnerability

Report suspected security vulnerabilities privately.

The intended primary reporting channel is GitHub
Private Vulnerability Reporting for the RetryLedger
repository:

https://github.com/AdraYesus/retryledger/security

Use the repository Security tab and select the private vulnerability reporting
option. The maintainer enabled it during development review. Continued
availability must be verified before package publication. No test report has
been submitted.

Do not disclose sensitive vulnerability details
through public issues, pull requests, discussions,
or other public communication channels.

If private reporting is unavailable, contact the
maintainer through an available private channel
without publishing sensitive technical details.

Maintainer profile:

https://github.com/AdraYesus

A dedicated alternative security contact has not
yet been established.

## Information to include

A useful vulnerability report should contain:

- A concise description of the vulnerability.
- Affected versions, commits, or components.
- Relevant environment and dependency information.
- Expected and observed security behavior.
- Minimal reproducible steps using synthetic data.
- Preconditions and relevant configuration.
- Potential security or operational impact.
- Sanitized evidence supporting the report.
- Suggested mitigation, if available.

A proposed severity assessment may be included,
but is not required.

Do not include production credentials, customer
records, personal information, private keys, or
unredacted external service responses.

## Security scope

Relevant security concerns may include:

- Authentication credential exposure.
- Sensitive information persistence or logging.
- Unauthorized operation lifecycle transitions.
- Operation identity or fingerprint compromise.
- Unsafe retries of ambiguous external operations.
- Incorrect reconciliation authorization.
- Provider account or destination mismatches.
- Stale worker and ownership enforcement failures.
- Transactional persistence and recovery weaknesses.
- Injection and malformed input vulnerabilities.
- Unsafe outbound network behavior.
- Resource exhaustion and unbounded retry behavior.
- Dependency and software supply chain vulnerabilities.
- Distribution integrity and release process weaknesses.

This list is illustrative rather than exhaustive.

Reports involving architecture weaknesses are
welcome even before implementation is complete.

## Severity classification

Severity is assessed using the available evidence,
exploitability, required privileges, affected
components, and potential impact.

| Severity | General description |
| --- | --- |
| Critical | Severe compromise of security or operation integrity |
| High | Significant exploitable security or reliability weakness |
| Medium | Limited-impact or conditional security weakness |
| Low | Minor weakness or defense-in-depth improvement |

A reliability defect may be security-sensitive when
it enables unauthorized actions, data exposure,
incorrect external writes, or other material harm.

Severity may be revised as investigation progresses.

## Response targets

The project aims to acknowledge valid security
reports according to the following targets:

| Severity | Initial acknowledgment target |
| --- | --- |
| Critical | 48 hours |
| High | 72 hours |
| Medium | 7 days |
| Low | 14 days |

These are best-effort targets for initial
acknowledgment, not guaranteed response times,
remediation deadlines, or contractual SLAs.

RetryLedger is currently maintained by an
independent developer with limited resources.

The maintainer will communicate material changes
in assessment or remediation plans when feasible.

## Responsible security research

Security research should be conducted responsibly
and within systems the researcher owns or is
explicitly authorized to test.

Use isolated environments, synthetic records,
mock providers, and dedicated test accounts.

Researchers must not:

- Access systems or accounts without authorization.
- Expose or retain another person's private data.
- Perform destructive testing against live systems.
- Disrupt services or other users.
- Use real customer transactions as test evidence.
- Exceed the authorization granted by a provider.
- Publish sensitive exploit details prematurely.

This policy does not grant authorization to test
GitHub, HubSpot, other external providers, or
third-party infrastructure.

It does not provide legal immunity or override
applicable laws or third-party terms.

## Vulnerability handling

The intended vulnerability management process is:

1. Receive and acknowledge the report.
2. Establish reproducibility and affected scope.
3. Assess severity and operational impact.
4. Identify appropriate containment measures.
5. Develop and review a controlled correction.
6. Execute relevant security and regression tests.
7. Evaluate release eligibility.
8. Coordinate appropriate disclosure.

Security fixes must not silently weaken approved
operation identity, evidence, persistence, recovery,
or retry safety requirements.

Unresolved critical or high-severity vulnerabilities
are release blockers under the project's intended
release governance.

## Coordinated disclosure

The project encourages coordinated disclosure
that allows reasonable investigation and remediation
before sensitive details are published.

Disclosure timing should consider the severity,
affected users, available mitigations, and
applicable obligations.

Public advisories may be issued through GitHub
Security Advisories when appropriate.

A CVE identifier may be requested when appropriate
and available. Assignment is not guaranteed.

Reporter acknowledgment may be included with
the reporter's consent.

The project does not currently operate a paid
bug bounty program.

## Credential and data protection

The intended SDK security architecture prohibits
persistent storage of authentication credentials.

Credentials should be supplied at runtime by
the host application.

The default persistence strategy is intended to
minimize sensitive payload retention and use
sanitized evidence and operation references.

Sensitive information must not be included in
public reports, test fixtures, logs, or examples.

The host application remains responsible for
appropriate authentication, authorization,
credential management, filesystem protection,
and deployment security.

## Software supply chain

The project intends to use:

- Reproducible dependency locking.
- Dependency vulnerability auditing.
- Secret scanning.
- Signed integration commits and release tags.
- Controlled dependency changes.
- Least-privilege automation.
- Reviewed and validated distribution artifacts.
- Trusted publishing where supported.

These controls are engineering requirements,
not claims of completed security certification.

A dependency lockfile does not independently
establish that every dependency is secure.

## Security limitations

RetryLedger does not claim to provide:

- Universal exactly-once external execution.
- Absolute prevention of duplicate external effects.
- Protection against a malicious host process.
- Tamper-proof local audit records.
- Guaranteed prevention of credential exposure.
- Native encryption of every storage backend.
- Guaranteed recovery from every failure.
- Regulatory compliance certification.
- Independent security audit certification.

Local transaction guarantees and worker fencing
cannot independently control external provider
behavior.

An uncertain external outcome must remain
explicitly unresolved when sufficient evidence
is unavailable.

The current architecture and policies describe
intended behavior. Implementation, security testing,
and release validation remain incomplete.

## Engineering references

- [Security and reliability architecture](docs/architecture/OSS-SAF-004_Security_and_Reliability.md)
- [Domain model](docs/architecture/OSS-SAF-003_Domain_Model.md)
- [Testing and release strategy](docs/architecture/OSS-SAF-005_Testing_and_Release.md)
- [Requirements traceability](docs/quality/requirements-traceability.md)
- [Contribution guidelines](CONTRIBUTING.md)
- [Code of Conduct](CODE_OF_CONDUCT.md)

Verify before you retry.
