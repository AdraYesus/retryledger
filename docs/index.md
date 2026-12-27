# RetryLedger

**Verify before you retry.**

RetryLedger is being developed as an open-source Python SDK
for durable operation tracking, safe API retries, and
evidence-driven reconciliation.

## Development status

!!! warning "Pre-alpha development"
    RetryLedger is currently under development.
    Architecture documents describe intended behavior,
    not verified production capabilities.
    No production-supported release is available.

Current development version: `0.1.0.dev0`.

## The problem

External API operations can produce ambiguous outcomes.

A timeout, interrupted connection, unexpected response,
or application crash does not necessarily establish
whether an external operation succeeded or failed.

Blindly repeating an uncertain operation can introduce
duplicate external effects and inconsistent business data.

RetryLedger is intended to address this problem through
durable operation identity, controlled lifecycle
transitions, provider-aware reconciliation, and
evidence-based retry authorization.

## Engineering principles

- Persist operation intent before external execution.
- Preserve immutable operation identity.
- Distinguish known outcomes from uncertain outcomes.
- Require evidence before retrying ambiguous operations.
- Preserve uncertainty independently of lifecycle state.
- Use transactional persistence and guarded transitions.
- Treat provider-specific guarantees explicitly.
- Minimize sensitive data persistence.
- Document reliability and security limitations.

These principles are implementation requirements.
Their fulfillment remains subject to testing and
acceptance validation.

## Architecture

| Document | Purpose |
| --- | --- |
| [System architecture](architecture/OSS-SAF-001_System_Architecture.md) | Components and architectural boundaries |
| [Technology stack](architecture/OSS-SAF-002_Technology_Stack.md) | Engineering tools and technology decisions |
| [Domain model](architecture/OSS-SAF-003_Domain_Model.md) | Operation identity, lifecycle, evidence, and recovery |
| [Security and reliability](architecture/OSS-SAF-004_Security_and_Reliability.md) | Threat boundaries and reliability requirements |
| [Testing and release](architecture/OSS-SAF-005_Testing_and_Release.md) | Validation strategy and release governance |

## Engineering governance

- [Decision register](decisions/decision-register.md)
- [Requirements traceability](quality/requirements-traceability.md)
- [Engineering build protocol](development/build-protocol.md)
- [Development roadmap](roadmap.md)

## Reliability boundaries

RetryLedger does not claim universal exactly-once
external execution.

Local persistence, transaction guarantees, and worker
ownership cannot independently control external
provider behavior.

An ambiguous external outcome must remain unresolved
when sufficient evidence is unavailable.

Provider-specific reconciliation capabilities and
idempotency guarantees must be evaluated explicitly.

## Project resources

- [Source repository](https://github.com/AdraYesus/retryledger)
- [Contribution guidelines](https://github.com/AdraYesus/retryledger/blob/main/CONTRIBUTING.md)
- [Security policy](https://github.com/AdraYesus/retryledger/blob/main/SECURITY.md)
- [Issue tracker](https://github.com/AdraYesus/retryledger/issues)

See the [SDK guide](guides/developer-tools.md) and [release checks](quality/qualification.md).

## License

RetryLedger is licensed under the Apache License,
Version 2.0.

Maintainer: Adrael Daniel Girma.

Verify before you retry.
