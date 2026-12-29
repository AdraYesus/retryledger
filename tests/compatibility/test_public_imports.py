"""Public imports must be the original classes in both import orders."""

import subprocess
import sys
from importlib import import_module
from pathlib import Path
from unittest import TestCase

import retryledger
from retryledger import errors, providers


class PublicImports(TestCase):
    def test_aliases_are_identical(self):
        groups = {
            retryledger: {
                "sdk": ["Client"],
                "domain.operation": ["OperationResult"],
                "config.settings": ["Settings"],
                "domain.lifecycle": ["State", "Effect"],
                "domain.errors": ["RetryLedgerError"],
            },
            providers: {
                "infrastructure.providers._transport": ["Bearer"],
                "infrastructure.providers.generic": ["GenericHTTP"],
                "infrastructure.providers.hubspot": ["HubSpotContacts"],
            },
            errors: {
                "application.execution": ["OutcomeUncommitted"],
                "application.recovery": ["ReconciliationError", "RecoveryUncommitted"],
                "domain.errors": [
                    "OperationConflict",
                    "OperationError",
                    "RetryLedgerError",
                    "ValidationError",
                ],
                "infrastructure.providers._transport": ["ProviderError"],
                "ports.storage": [
                    "StaleSnapshot",
                    "StorageError",
                    "StorageIntegrityError",
                    "StorageUnavailable",
                ],
            },
        }
        for public, modules in groups.items():
            for path, names in modules.items():
                original = import_module("retryledger." + path)
                for name in names:
                    self.assertIn(name, public.__all__)
                    self.assertIs(getattr(public, name), getattr(original, name))
        self.assertTrue(issubclass(errors.OperationConflict, errors.OperationError))
        self.assertTrue(issubclass(errors.StaleSnapshot, errors.StorageError))
        self.assertTrue(issubclass(errors.StorageError, retryledger.RetryLedgerError))
        self.assertTrue(Path(retryledger.__file__).with_name("py.typed").is_file())
        with self.assertRaises(AttributeError):
            vars(retryledger)["__getattr__"]("UnlistedClient")

    def test_fresh_import_orders(self):
        prelude = """
import sys
sys.path.insert(0, sys.argv[1])
import retryledger.domain.lifecycle
assert not {"httpx", "pydantic", "retryledger.sdk", "retryledger.cli",
            "retryledger.testing", "retryledger.demo"} & sys.modules.keys()
"""
        public = "from retryledger import Client, State, Settings\n"
        legacy = "from retryledger.sdk import Client as Original\n"
        for imports in (public + legacy, legacy + public):
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    prelude + imports + "assert Client is Original",
                    str(Path(retryledger.__file__).resolve().parents[1]),
                ],
                check=True,
                timeout=30,
            )
