"""Local, read-only inspection. No provider or credential configuration is accepted."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from importlib import import_module
from pathlib import Path
from typing import Never
from uuid import UUID

from retryledger.demo import run_demo
from retryledger.domain.claims import require_id
from retryledger.domain.errors import RetryLedgerError
from retryledger.infrastructure.storage._database import _require_wal_fix, _verify
from retryledger.infrastructure.storage._guard import Guard
from retryledger.infrastructure.storage.sqlite import _read
from retryledger.ports.storage import StorageUnavailable


def inspect_operation(path: Path, operation_id: UUID, *, history: bool) -> dict[str, object]:
    """Read a coherent verified snapshot from a trusted host-local ledger."""
    require_id(operation_id)
    if path.as_posix().startswith("//") or path.is_symlink() or not path.is_file():
        raise ValueError("Expected an existing local ledger")
    uri = path.absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2, autocommit=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        identity, suspended = _verify(db)
        suspended = suspended or Guard(path, identity, 0).blocked()
        op = _read(db, operation_id.hex)
        if op is None:
            raise LookupError("Operation unavailable")
    result = op.result
    view: dict[str, object] = {
        "operation_id": str(operation_id),
        "state": result.state.name,
        "effect": result.effect.name,
        "revision": result.revision,
        "attempts": result.attempt_count,
        "lookups": result.reconciliation_count,
        "updated_at": result.updated_at.isoformat(),
        "next_action_at": result.next_action_at.isoformat() if result.next_action_at else None,
        "suspended": suspended,
    }
    if history:
        view["events"] = [
            {
                "sequence": event.sequence,
                "kind": event.kind.name,
                "revision": event.revision,
                "at": event.occurred_at.isoformat(),
            }
            for event in op.events
        ]
    return view


def _check_demo_runtime() -> None:
    """Diagnose a known incompatible runtime before opening demo resources."""
    try:
        _require_wal_fix()
    except StorageUnavailable:
        version = ".".join(map(str, sqlite3.sqlite_version_info))
        print(
            f"RetryLedger demo cannot use linked SQLite {version}. "
            "Choose a Python build with SQLite 3.51.3 or newer, or exactly 3.44.6 or 3.50.7. "
            "Create a fresh virtual environment and repeat the SQLite version check.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None


def _emit(command: str, ledger: str = "", operation: str = "") -> None:
    if command == "demo":
        _check_demo_runtime()
    try:
        if command == "demo":
            data = run_demo()
        else:
            data = inspect_operation(Path(ledger), UUID(operation), history=command == "history")
    except (RetryLedgerError, ValueError, OSError, sqlite3.Error, LookupError):
        print("RetryLedger command failed. Check the ledger and operation ID.", file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(data, sort_keys=True))


def _show(ledger: str, operation: str) -> None:
    """Print a redacted operation summary."""
    _emit("show", ledger, operation)


def _history(ledger: str, operation: str) -> None:
    """Include ordered lifecycle events."""
    _emit("history", ledger, operation)


def _demo() -> None:
    """Run a disposable offline simulation."""
    _emit("demo")


def _typer(args: list[str]) -> None:
    try:
        typer = import_module("typer")
    except ImportError:
        print("Typer unavailable. Omit --typer or install the cli extra.", file=sys.stderr)
        raise SystemExit(2) from None
    app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
    app.command("show")(_show)
    app.command("history")(_history)
    app.command("demo")(_demo)
    app(args=args, prog_name="retryledger")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, "Invalid arguments. Use python -m retryledger --help.\n")


def main(args: list[str]) -> None:
    """Use the portable command parser by default and Typer when explicitly selected."""
    if args[:1] == ["--typer"]:
        _typer(args[1:])
        return
    parser = _Parser(
        prog="retryledger",
        description="Inspect a local ledger or run the offline demo.",
        epilog="Prefix commands with --typer to use the optional cli extra.",
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="simulate a lost contact creation response")
    for name, description in (("show", "operation summary"), ("history", "summary and events")):
        sub = commands.add_parser(name, help=description)
        sub.add_argument("ledger", metavar="FILE")
        sub.add_argument("operation", metavar="UUID")
    parsed = parser.parse_args(args)
    _emit(parsed.command, getattr(parsed, "ledger", ""), getattr(parsed, "operation", ""))
