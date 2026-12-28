# RetryLedger developer tools

## Install and try the published preview

This is an offline, pre-alpha evaluation. Use only synthetic data and mock
providers: do not configure real credentials, customer records or production
writes. Installation needs network access to PyPI; the demo does not.

### Windows (PowerShell)

Install Python 3.12–3.14 with the Windows Python launcher. In a disposable
working directory (no source checkout required), choose an installed minor
version; the example uses 3.12. Use the new environment's interpreter directly
so virtual environment activation is not required.

```powershell
py -3.12 -m venv .venv
& ".\.venv\Scripts\python.exe" -c "import sqlite3, sys; print(sys.executable); print(sys.version); print(sqlite3.sqlite_version)"
```

Check the versions against the runtime requirements below before continuing.

```powershell
& ".\.venv\Scripts\python.exe" -m pip install "retryledger==0.1.0.dev1"
& ".\.venv\Scripts\python.exe" -m retryledger demo
```

### Linux and macOS (Bash or Zsh)

In a disposable working directory, use the executable for an installed Python
3.12–3.14 build with `venv` and `pip` available. Change `python3.12` to the
installed supported minor version if needed. These commands are the same on
Linux and macOS.

```sh
python3.12 -m venv .venv
.venv/bin/python -c "import sqlite3, sys; print(sys.executable); print(sys.version); print(sqlite3.sqlite_version)"
```

Check the versions against the runtime requirements below before continuing.

```sh
.venv/bin/python -m pip install "retryledger==0.1.0.dev1"
.venv/bin/python -m retryledger demo
```

### SQLite runtime requirements and troubleshooting

The version check prints the interpreter path, Python version and the SQLite
version linked to that interpreter. The standalone `sqlite3` command may use a
*different* library, and a supported Python minor version alone does not
establish SQLite compatibility.

The preview requires SQLite **3.51.3 or newer**, or the specific **3.44.6** or
**3.50.7** backport releases of the
[WAL-reset fix](https://sqlite.org/wal.html#walresetbug). If the version is not
accepted, stop: the SDK rejects that runtime with `StorageUnavailable` mentioning
the WAL-reset fix before opening a ledger. The CLI may report only `RetryLedger
command failed. Check the ledger and operation ID.` (exit code 1); check the
linked SQLite version rather than treating this generic message as proof of a
particular cause. Install a Python build linked to an accepted SQLite release
and create a fresh virtual environment using that interpreter. Repeat the
version check and installation.
Upgrading the standalone SQLite shell or installing a Python package with a
similar name is not sufficient evidence that the Python-linked library changed.
Do not bypass the runtime check or modify the storage guard. See the
[qualification limits](../quality/qualification.md#storage-and-performance).

If Python or `venv` is not found, check the installed executable and install the
appropriate Python/venv support for your operating system. If installation or
`No module named retryledger` errors appear, use the same environment's Python
for `-m pip install` and `-m retryledger`, and verify that the installation
completed. Do not substitute the system Python after creating the environment.

### Expected output

On success the CLI exits with code 0 and prints JSON. Look for these fields
(the output also includes an `events` array):

```json
{"initial": "UNKNOWN", "recovered": "CONFIRMED", "lookups": 1, "writes": 1}
```

The demo uses a temporary ledger, simulated credentials and an HTTPX mock
transport. One contact creation succeeded, but its response was lost. A lookup
confirmed the outcome and submitting the same key again caused no second write.
The demo does not contact a service or retain a database after it exits.

## Run the examples from a source checkout

From the repository root on Windows, Linux or macOS, install the locked
project environment using uv. Check the interpreter and linked SQLite again
before running the two offline examples. The commands are the same in
PowerShell, Bash and Zsh.

```sh
uv sync --locked
uv run --locked --no-sync python -c "import sqlite3, sys; print(sys.executable); print(sys.version); print(sqlite3.sqlite_version)"
uv run --locked --no-sync python -m retryledger demo
uv run --locked --no-sync python examples/offline_submission.py
```

Both examples use temporary databases, simulated credentials and HTTPX mock transports.
They do not contact a service or keep a database after exit.

The first command prints the demo JSON described above. The Python example shows a
generic HTTPS receipt. Two identical submissions share an operation ID and produce one
simulated write; expect `state: SUCCEEDED`, `same_operation: true` and `writes: 1`.
These examples exercise specific provider contracts. They cannot guarantee
exactly-once execution for arbitrary services.

## Integrate a client

The host supplies a trusted, account-bound provider and owns its lifetime. Open the
provider outside the client context. See `examples/offline_submission.py` for the complete
setup. The following excerpt assumes an existing trusted ledger and a configured adapter.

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
