# RetryLedger developer tools

## Install and try the published preview

Try RetryLedger `0.1.0.dev1` in an empty directory. This pre-alpha demo
uses synthetic data, a temporary SQLite ledger and a simulated CRM.
Never use real credentials, customer data or production writes.
Installation from PyPI needs network access. The demo runs offline.
The base package includes the demo. You can skip cloning the repository,
activating the environment and installing optional extras.

### Windows (PowerShell)

Start in an empty directory with the Windows Python launcher. For Python
`3.13` or `3.14`, replace `-3.12` with `-3.13` or `-3.14`. Create the environment,
then check the interpreter path and the Python and SQLite versions.

```powershell
py -3.12 -m venv .venv
& ".\.venv\Scripts\python.exe" -c "import sqlite3, sys; print(sys.executable); print(sys.version); print(sqlite3.sqlite_version)"
```

**Stop unless** Python is 3.12–3.14 and the last line shows SQLite
**3.51.3 or newer**, **3.44.6** or **3.50.7**.
If the check fails, [choose a compatible Python build](#sqlite-runtime-requirements-and-troubleshooting)
and start again. Otherwise, install the preview from PyPI. Run the
offline demo only after installation succeeds.

```powershell
& ".\.venv\Scripts\python.exe" -m pip install "retryledger==0.1.0.dev1"
& ".\.venv\Scripts\python.exe" -m retryledger demo
```

[Check the expected output](#expected-output).

### Linux and macOS (Bash or Zsh)

Start in an empty directory with `venv` and `pip` available. Substitute
`python3.13` or `python3.14` for `python3.12` if needed. Create the environment,
then check the interpreter path and the Python and SQLite versions.

```sh
python3.12 -m venv .venv
.venv/bin/python -c "import sqlite3, sys; print(sys.executable); print(sys.version); print(sqlite3.sqlite_version)"
```

**Stop unless** Python is 3.12–3.14 and the last line shows SQLite
**3.51.3 or newer**, **3.44.6** or **3.50.7**.
If the check fails, [choose a compatible Python build](#sqlite-runtime-requirements-and-troubleshooting)
and start again. Otherwise, install the preview from PyPI. Run the
offline demo only after installation succeeds.

```sh
.venv/bin/python -m pip install "retryledger==0.1.0.dev1"
.venv/bin/python -m retryledger demo
```

### Expected output

On success the demo exits with code 0 and prints JSON. Alongside the
`events` array, look for these fields.

```json
{"initial": "UNKNOWN", "recovered": "CONFIRMED", "lookups": 1, "writes": 1}
```

1. The simulated CRM saves a contact, but the response gets lost. The client
   records `UNKNOWN` because it cannot see what happened.
2. A second client opens the same ledger. One lookup matches the operation
   ID and request fingerprint on the contact, so the result is `CONFIRMED`.
3. The client submits the same key and payload again. It gets the existing
   result. The simulated CRM still has one write.

The demo removes the temporary ledger on exit. Running it again starts
a separate simulation.

**An empty lookup does not prove the write failed.** A newly created
contact may not be visible yet. Keep the original operation ID and key.
Wait for a permitted lookup or escalate for manual review.
[Do not create a new key to bypass uncertainty](#decide-what-happens-next).

### SQLite runtime requirements and troubleshooting

**Unsupported SQLite.** The SDK checks Python's linked SQLite library
before opening a ledger. It requires SQLite **3.51.3 or newer**, or the
specific **3.44.6** or **3.50.7** backports of the
[WAL-reset fix](https://sqlite.org/wal.html#walresetbug). An unsupported
runtime raises `StorageUnavailable` in the SDK. Choose a compatible Python
build, create a fresh environment in a new directory and repeat the check.
Upgrading the standalone SQLite shell or installing a similarly named
package does not verify which library Python uses. Never bypass the
[storage checks](../quality/qualification.md#storage-and-performance).

**Demo exits with code 1.** The published `0.1.0.dev1` CLI may print
`RetryLedger command failed. Check the ledger and operation ID.`
The demo supplies its own operation ID; first repeat the version check
with the same interpreter. In the newer source checkout, a rejected
SQLite version prints the detected linked version and the supported
versions, with instructions to create a fresh virtual environment.
Other demo failures still use the redacted generic error. A passed
version check is not a guarantee that a ledger or provider is usable.

**Python or `venv` unavailable.** Verify that the selected Python version
and its virtual environment support are installed.

**Installation failed or `No module named retryledger`.** Confirm that
installation succeeded and use the same environment's Python for
`-m pip install` and `-m retryledger demo`.

## Run the examples from a source checkout

From the repository root on Windows, Linux or macOS, install the locked
project environment using uv. Check the interpreter and linked SQLite again
before running the two offline examples. The commands are the same in
PowerShell, Bash and Zsh.

```sh
uv sync --locked
uv run --locked --no-sync python -c "import sqlite3, sys; print(sys.executable); print(sys.version); print(sqlite3.sqlite_version)"
```

Apply the [same SQLite requirements](#sqlite-runtime-requirements-and-troubleshooting)
to this interpreter. Stop if it fails the check. Otherwise run both examples.

```sh
uv run --locked --no-sync python -m retryledger demo
uv run --locked --no-sync python examples/offline_submission.py
```

Both examples use temporary databases, simulated credentials and HTTPX mock transports.
They do not contact a service or keep a database after exit.

The demo prints the JSON described above. The Python example shows a
generic HTTPS receipt. Two identical submissions share an operation ID and produce one
simulated write. Expect `state: SUCCEEDED`, `same_operation: true` and `writes: 1`.
These examples exercise specific provider contracts. They cannot guarantee
exactly-once execution for arbitrary services.

## Recover a lost contact response in Python

**Source checkout only.** The published 0.1.0.dev1 package lacks these new imports.
Use the locked checkout environment above. Run these nine lines as a script with
assertions enabled. Success is silent.

```python
from retryledger import State, testing
with testing.lost_contact_response() as demo:
    key, contact = "signup-1", {"properties": {"email": "ada@example.invalid"}}
    first = demo.client.execute(key, contact)
    client = demo.reopen()
    recovered = client.reconcile(first.operation_id)
    assert first.state is State.UNKNOWN and recovered.state is State.CONFIRMED
    repeated = client.execute(key, contact)
    assert repeated == recovered and (demo.writes, demo.lookups) == (1, 1)
```

The first create reaches a simulated CRM. It saves the contact and loses the reply.
The client records `UNKNOWN`. Reopening closes the old client and adapter, then opens
the same SQLite file. The lookup finds the matching operation marker and fingerprint.
An empty lookup would leave the outcome uncertain. Wait for a permitted lookup or
request review. Never change the key to force another write.

The final submission demonstrates duplicate handling after confirmation. Use
`get` or `find` to inspect an operation without submitting it again. The two counters
measure accepted creates and lookup requests at the mock service. Each context owns
its clients and temporary files. Use one caller and synthetic inputs only.

For explicit provider setup, run `examples/offline_submission.py` from this checkout.
It uses `Client` and `Settings` from `retryledger`, and `Bearer` and `GenericHTTP` from
`retryledger.providers`. Its mock returns a receipt with the request's idempotency key.
A missing marker leaves the result uncertain. Generic HTTP has no authoritative lookup,
so reconciliation can require manual review. Existing import paths remain supported.

### Explain a snapshot

In the same checkout, use `from retryledger import explain` and call `explain(first)`
on the original result. Even after recovery, that earlier snapshot still describes an
uncertain write. Use `explain(recovered)` to see what the lookup established.
The function reads only the state and effect. It does no I/O and grants no permission
to send. Use the enums for program logic. Display `next_action_at` separately when
present. A timestamp alone cannot authorize a retry.

Specific exceptions are available from `retryledger.errors`. On `OperationConflict`,
inspect the original intent. On `OutcomeUncommitted` or `RecoveryUncommitted`, retain
the operation ID and reload after storage recovers. The result may already be durable.
Settings validation still raises Pydantic errors. Keep raw exceptions out of logs.

## Show recorded status to an agent

**Source checkout only.** After the locked environment and SQLite check above,
run the framework-neutral example from the repository root.

```sh
uv run --locked --no-sync python examples/offline_agent_workflow.py
```

No model, external API, framework, real credentials or customer data are used.
Each single-caller simulation owns a temporary ledger and mock transport.

- `lost_contact`: a lost acknowledgement leaves the result `UNKNOWN / UNRESOLVED`.
  Reloading after restart does not contact the provider. One host-authorized lookup
  establishes `CONFIRMED / VERIFIED_COMPLETION`. The test counters report one write
  and one lookup, including the controlled duplicate test after confirmation.
- `uncorrelated_receipt`: HTTP 201 without matching proof leaves the result
  `UNKNOWN / UNRESOLVED`. The unsupported lookup route leads to
  `MANUAL_REVIEW / UNRESOLVED`. There is one mock request total. Stop automation;
  neither an absent receipt nor manual review authorizes another write.

Each status contains only `operation_id`, `state`, `effect`, `revision` and
`next_action_at` (an ISO 8601 UTC timestamp or null). Old snapshots stay unchanged
after recovery. IDs and timestamps vary across runs. The separate test counters
are simulation diagnostics, not part of a status interface or production telemetry.

The host authenticates the caller, binds one authorized business action to its
original key, intent and account/route, and owns the client and credentials.
The example uses a fixed synthetic mapping; it is not an authentication service
or a sandbox. Present only the scoped five-field status to the consumer, not the
client, key, ledger, provider, raw payload, response or reference. Treat IDs and
timestamps as sensitive. The example-local zero-argument reader uses `find` and
`get`; missing or inaccessible state and known SDK errors return
`{"error":"operation_unavailable"}`. Do not infer nonexecution from that response
or create a new key to bypass uncertainty.

The host alone selects the original submission and any later reconciliation.
Reload durable state before deciding; an edited JSON snapshot, timestamp or
model suggestion grants no authority. Only the SDK decides due time and evidence.
`execute` is not a status query: it can send a pending write. Never expose it,
recovery actions, free-form IDs or arbitrary destinations as agent tools here.
This example has no autonomous retry or dispatch path. Unexpected errors stop
the simulation; inspect privately rather than logging raw exceptions or replaying.
Real deployments need their own durable host mapping and access controls.

## Recover a contact with delayed visibility

**Source checkout only.** After the locked environment and SQLite check above,
run this companion example from the repository root.

```sh
uv run --locked --no-sync python examples/offline_delayed_visibility.py
```

The real HubSpot contact adapter talks only to an HTTPX mock transport. The mock
saves a synthetic contact, loses the response and returns a successful but empty
first lookup. The operation stays `UNKNOWN / UNRESOLVED`. A fresh client and
adapter reopen the same temporary ledger with the original operation ID and key;
`after_reopen` matches `first_lookup`, including its persisted `next_action_at`.
Calling reconciliation before that deadline returns the same status without another
request. The host advances a shared simulated UTC clock to the stored deadline
(no sleep). The next permitted lookup matches the operation marker and fingerprint
and establishes `CONFIRMED / VERIFIED_COMPLETION`. The final read after reopening
does not contact the mock. An empty lookup never authorizes another write.

On success the example prints six five-field status snapshots and separate
`test_counters`: `{"writes": 1, "lookups": 2, "requests": 3}`.
It checks the event history for exactly one execution and two reconciliations.
The operation ID varies; the synthetic lookup delay is ten seconds, not a claim
about real HubSpot search timing. Each client and adapter is closed before
reopening; temporary files are removed on exit. Unexpected results stop the
example with a redacted error and nonzero exit code, not another submission.

This is an offline, single-caller demonstration, not a live portal test or an
agent authorization interface. Only the host may choose to reconcile; keep the
original identity, respect due time, and escalate unresolved conflicts for review.
No real credentials, customer data, external service calls or universal
exactly-once guarantee are involved.

## Integrate a client

The host supplies a trusted, account-bound provider and owns its lifetime. Open the
provider outside the client context. See `examples/offline_submission.py` for the complete
setup. The following excerpt uses legacy imports compatible with both the published
preview and the source checkout. It assumes an existing trusted ledger and a configured
adapter. For the newer source checkout only, replace the three RetryLedger import
lines with `from retryledger import Client, Settings, State`. Keep the legacy imports
when using the published `0.1.0.dev1` package.

```python
from pathlib import Path

from retryledger.config.settings import Settings
from retryledger.domain.lifecycle import State
from retryledger.sdk import Client

settings = Settings(path=Path("orders.sqlite"), batch_size=20)
with Client(settings, provider) as client:
    result = client.execute("order-42", {"quantity": 2})
    if result.state is State.UNKNOWN:
        result = client.reconcile(result.operation_id)
    events = client.history(result.operation_id)
```

Use `create=True` once for a new ledger. Opening an absent ledger fails by default.
A client uses one namespace, provider account and route. Use a separate client per route.
Close stops new calls and does not interrupt an in-flight request or close a shared adapter.
Supply a trusted UTC clock to all layers when overriding the default.
Keep authentication in the adapter callback. Avoid secrets and personal data in keys.

| Setting | Default | Accepted value |
|---|---|---|
| path | required | Local pathlib.Path in a trusted directory |
| timeout_ms | 2000 | SQLite busy timeout from 0 to 30000 ms |
| lease_seconds | 120 | Execution and lookup lease from 1 to 3600 seconds |
| batch_size | 100 | Recovery page size from 1 to 100 |

Settings reject extra fields and implicit type conversions. A lease cannot stop an
external request. Set it with adequate headroom for the actual provider and local I/O.

## Decide what happens next

| Method | Behavior |
|---|---|
| execute(key, payload) | Register or reuse a scoped key and make at most one initial attempt. A changed fingerprint conflicts. |
| find(key), get(operation_id) | Reload durable state. A missing or out-of-route key returns None. A missing or out-of-route ID raises an operation error. |
| history(operation_id) | Return ordered lifecycle events without request or response bodies. Duplicate submission decisions are separate. |
| reconcile(operation_id) | Check a due uncertain operation. Generic HTTP has no authoritative lookup and escalates to review. |
| recover(operation_id) | Take one recovery step, including clearing an expired lease or retry plan. |
| process_due() | Process one bounded page of recovery work. Schedule future polls in the host. This never sends a business write. |
| schedule_retry(operation_id) | Persist a guarded plan only when the operation is RETRYABLE. |
| dispatch_scheduled(operation_id, inputs) | Explicitly send a due attempt after rechecking account, evidence, policy and the original fingerprint. |
| cancel(operation_id, revision=..., actor_id=..., reason=...) | Cancel only an eligible operation with verified absence of effect and recorded host authorization. |
| close() | Disable subsequent calls. The context manager closes the client automatically. |

For dispatch supply `Inputs(payload)` from `retryledger.ports.provider` or a callable taking
the stored intent and returning Inputs. Missing or changed inputs block dispatch.
If outcome persistence fails, reload the original ID or key before deciding what to do.
Never create a fresh key to bypass uncertainty. A missing lookup result cannot prove absence.

The host authenticates the actor. Cancellation is disabled unless the host supplies an
`authorize_and_record` callback to Client. Before returning exactly True, verify authority
for this route and durably record the Cancellation request, including actor UUID, operation ID,
revision, timestamp and CancelReason.WITHDRAWN or CancelReason.SUPERSEDED. Keep this
authorization log separate from the lifecycle record. Approval may race another update.
Only the committed CANCELLED event establishes success. A stale revision requires fresh review.
There is no CLI action for forcing confirmation, cancellation, retry or failure.

## Inspect a trusted local ledger

```powershell
& ".\.venv\Scripts\python.exe" -m retryledger --help
& ".\.venv\Scripts\python.exe" -m retryledger show ".\orders.sqlite" $operationId
& ".\.venv\Scripts\python.exe" -m retryledger history ".\orders.sqlite" $operationId
```

Set $operationId to an actual UUID from the SDK. Both commands use a read-only SQLite
connection with schema and snapshot checks. They emit JSON to stdout. The output omits
account, key, fingerprint, contact reference, credentials and business fields. Treat IDs
and timestamps as sensitive operational metadata. File access is the authorization boundary.
The reader has ledger-wide visibility. Use only with trusted local files. SQLite may require
access to WAL sidecars. Never inspect a copied main file detached from its active WAL.

The standard parser needs no CLI extra. With the optional Typer dependency installed,
prefix the command with `--typer`, for example `python -m retryledger --typer demo`.
Exit codes are 0 for success, 1 for an operation or ledger error and 2 for invalid usage or
a missing optional frontend. Keep secrets out of command arguments.

## Operational limits

Use disposable files until the SQLite WAL-reset fix has been verified for your runtime.
Restores require write suspension and a separate host assessment before any dispatch.
The examples do not provision HubSpot properties or verify live portal permissions.

## Storage recovery

A new ledger creates a 65-byte `.rlguard` companion in the same trusted directory.
Use a single local path and one upgraded SDK version for every process. Keep it private.
Do not use aliases, hard links, network shares, independent copies, older SDK writers or
direct SQL writers. Those can bypass the guard. Never delete or replace an active guard.

Every write, including the check before dispatch or lookup, takes an exclusive OS lock
on this file. The writer records a fresh incident ID and flushes it to disk before opening
the SQLite transaction. Other writers wait up to the configured guard timeout. SQLite
has its own busy timeout. No lock spans a provider request. A successful write or ordinary
rejection clears the guard. An interrupted writer, SQLITE_FULL or SQLITE_IOERR during a
guarded operation leaves the guard armed. A crash after commit can therefore require review
even if the database is consistent. Read-only inspection remains available when SQLite
itself can read the ledger. The CLI can report suspension while a writer is active.

### Host procedure

1. Stop workers and isolate the ledger. Account for requests already in flight. Preserve
   the database, WAL and companion files. Inspect storage health, restore capacity and
   take a consistent backup. Do not infer external failure from a local error.
2. Use a trusted maintenance process running the same code. For an existing v1 ledger
   with no companion, confirm its provenance and history offline before calling
   `ledger.prepare_guard()` once. This creates a blocked guard. If the guard is damaged,
   mismatched or unexpectedly absent, quarantine the files and investigate first.
3. Record the incident ID and recovery decision in the host audit log. A host-authorized
   operator must approve the exact incident. The ID is a concurrency check, not a credential.
4. With all workers still stopped, use the reviewed ID. The adapter rechecks identity,
   schema, manual suspension, SQLite integrity, foreign keys and each operation snapshot.
   It exercises a FULL commit before clearing the guard. It never lifts a manual
   `suspend()`, changes an operation or calls a provider.

```python
from pathlib import Path
from retryledger.infrastructure.storage.sqlite import SQLiteLedger

ledger = SQLiteLedger(Path("orders.sqlite"))
print(ledger.storage_incident())  # None means no pending guard incident
# Separate approved maintenance step, using the recorded incident ID
# ledger.resume_after_storage_check(approved_incident_id)
```

5. Inspect the result before readmitting workers. Preserve uncertain attempts, allow leases
   to expire and reconcile with provider evidence. Never replay solely because storage
   recovered. Verify restored backups separately and keep stale restores suspended.

The checksum detects damage and ledger mismatches. It cannot detect a deliberately replaced
file or an old matching backup. The mechanism assumes working local locks and durable flushes.
If arming fails, the SDK refuses the operation before SQLite work. A failed medium may also
prevent recording the incident. Stop the host on any such error. The guard cannot revoke
dispatch already authorized, detect all media failures or establish sufficient future capacity.
