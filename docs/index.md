# RetryLedger

**Verify before you retry.**

Your CRM creates a contact, but the response times out. Should you send
the request again? RetryLedger is a Python SDK that records the operation
in SQLite so you can check what happened before deciding whether to retry.

## Development status

!!! warning "0.1.0.dev1 · Public pre-alpha"
    Use synthetic data and simulated providers only. Keep real credentials,
    customer records and production writes out of this preview.
    No release is supported for production use.

[Performance qualification remains open](roadmap.md#open-performance-requirement).

## Try the offline demo

Start in an empty directory with Python 3.12–3.14. Choose your platform
for the SQLite check, installation and demo. You need network access to
install the package from PyPI. The demo needs no checkout or API key.

- [Windows PowerShell](guides/developer-tools.md#windows-powershell)
- [Linux and macOS](guides/developer-tools.md#linux-and-macos-bash-or-zsh)

## The problem

A timeout tells you the client missed the response. The service may
already have saved the contact. In the demo, the first client records
`UNKNOWN`. A second client opens the same ledger and finds a contact
that matches the original operation. The outcome becomes `CONFIRMED`.

Look for **one lookup and one write**. Repeating the original request
after confirmation returns the recorded result. If a lookup finds nothing,
the outcome can still be uncertain. Keep the original key and operation ID.
[Check what to do next](guides/developer-tools.md#decide-what-happens-next)
before considering another write.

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
