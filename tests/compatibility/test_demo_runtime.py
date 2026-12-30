"""Demo runtime errors must not be confused with ledger or provider failures."""

import json
import sqlite3
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
from unittest import TestCase
from unittest.mock import MagicMock, patch

from retryledger.cli.commands import main
from retryledger.ports.storage import StorageUnavailable


class DemoRuntimeTests(TestCase):
    def check_rejected(self, invoke, version):
        out, err = StringIO(), StringIO()
        with (
            patch.object(sqlite3, "sqlite_version_info", version),
            patch("retryledger.cli.commands.run_demo") as demo,
            patch.object(sqlite3, "connect") as connect,
            redirect_stdout(out),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as caught,
        ):
            invoke()
        self.assertEqual(caught.exception.code, 1)
        demo.assert_not_called()
        connect.assert_not_called()
        self.assertEqual(out.getvalue(), "")
        self.assertIn("linked SQLite " + ".".join(map(str, version)), err.getvalue())
        self.assertIn("3.51.3 or newer, or exactly 3.44.6 or 3.50.7", err.getvalue())
        self.assertIn("fresh virtual environment", err.getvalue())
        self.assertNotIn("operation ID", err.getvalue())

    def test_rejected_argparse_versions(self):
        for version in ((3, 44, 5), (3, 44, 7), (3, 50, 4), (3, 50, 8), (3, 51, 2)):
            with self.subTest(version=version):
                self.check_rejected(lambda: main(["demo"]), version)

    def test_rejected_optional_frontend_route(self):
        module = MagicMock()
        routes = {}

        def register(name):
            def bind(func):
                routes[name] = func
                return func

            return bind

        module.Typer.return_value.command.side_effect = register
        with patch("retryledger.cli.commands.import_module", return_value=module):
            main(["--typer", "demo"])
        self.check_rejected(routes["demo"], (3, 50, 4))

    def test_rejected_real_typer_when_installed(self):
        if find_spec("typer") is None:
            self.skipTest("Optional Typer frontend unavailable")
        self.check_rejected(lambda: main(["--typer", "demo"]), (3, 50, 4))

    def test_supported_versions_keep_success_json(self):
        result = {"initial": "UNKNOWN", "recovered": "CONFIRMED", "writes": 1, "lookups": 1}
        for version in ((3, 44, 6), (3, 50, 7), (3, 51, 3), (3, 55, 0)):
            with self.subTest(version=version):
                out, err = StringIO(), StringIO()
                with (
                    patch.object(sqlite3, "sqlite_version_info", version),
                    patch("retryledger.cli.commands.run_demo", return_value=result) as demo,
                    redirect_stdout(out),
                    redirect_stderr(err),
                ):
                    main(["demo"])
                demo.assert_called_once_with()
                self.assertEqual(out.getvalue(), json.dumps(result, sort_keys=True) + "\n")
                self.assertEqual(err.getvalue(), "")

    def test_unrelated_storage_failure_remains_redacted(self):
        out, err = StringIO(), StringIO()
        with (
            patch(
                "retryledger.cli.commands.run_demo",
                side_effect=StorageUnavailable("sensitive ledger details"),
            ),
            redirect_stdout(out),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as caught,
        ):
            main(["demo"])
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(
            err.getvalue(), "RetryLedger command failed. Check the ledger and operation ID.\n"
        )

    def test_inspection_does_not_use_demo_preflight(self):
        out, err = StringIO(), StringIO()
        with (
            patch.object(sqlite3, "sqlite_version_info", (3, 50, 4)),
            patch(
                "retryledger.cli.commands.inspect_operation",
                side_effect=StorageUnavailable("private path"),
            ) as inspect,
            redirect_stdout(out),
            redirect_stderr(err),
            self.assertRaises(SystemExit) as caught,
        ):
            main(["show", "private.sqlite", "00000000-0000-0000-0000-000000000001"])
        inspect.assert_called_once()
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(
            err.getvalue(), "RetryLedger command failed. Check the ledger and operation ID.\n"
        )
