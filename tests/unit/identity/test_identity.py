"""Offline checks for scoped identity, immutable comparisons and v1 encoding."""

from dataclasses import FrozenInstanceError, replace
from itertools import permutations
from unittest import TestCase

from retryledger.domain.errors import OperationConflict, ValidationError
from retryledger.domain.identity import IntentIdentity, OperationKey, identify

KEY = OperationKey("shop", "crm", "a", "42")


def make(
    payload: object,
    *,
    key: OperationKey = KEY,
    action: str = "create",
    target: str = "contacts",
    params: dict[str, object] | None = None,
) -> IntentIdentity:
    return identify(
        key,
        operation_type=action,
        target=target,
        payload=payload,
        parameters={} if params is None else params,
    )


class IdentityTests(TestCase):
    def test_reference_vector(self) -> None:
        result = make({"b": [1, 1.0, True, None], "a": "\u1200"})
        self.assertEqual(result.version, 1)
        self.assertEqual(
            result.digest, "0060a28818e227f62f1aa8ffdeb71f0ba28b64a0af63ef6cd477f02890b8a1b8"
        )

    def test_duplicate_and_nested_order(self) -> None:
        """DOM-QA-002 and DOM-QA-017."""
        items = [("a", 1), ("b", 2), ("c", None), ("d", [True])]
        stored = make({"nested": dict(items)}, params={"a": 1, "b": 2})
        for order in permutations(items):
            duplicate = make({"nested": dict(order)}, params={"b": 2, "a": 1})
            self.assertTrue(stored.matches_submission(duplicate))

    def test_scoped_identity(self) -> None:
        """DOM-QA-004, SEC-QA-012, INV-002."""
        stored = make({})
        for name in ("namespace", "provider", "provider_account", "idempotency_key"):
            other = make({}, key=replace(KEY, **{name: "OTHER"}))
            self.assertFalse(stored.matches_submission(other))
            self.assertNotEqual(stored.digest, other.digest)

    def test_same_key_conflicts(self) -> None:
        """DOM-QA-003, DOM-QA-018, INV-004."""
        stored = make({})
        for incoming in (
            make({"a": None}),
            make({}, action="delete"),
            make({}, target="deals"),
            make({}, params={"notify": False}),
        ):
            with self.assertRaises(OperationConflict):
                stored.matches_submission(incoming)

    def test_types_order_and_unicode_are_preserved(self) -> None:
        values = [None, False, 0, 0.0, -0.0, "0", {}, [], [1, 2], [2, 1], "é", "e\u0301"]
        self.assertEqual(len({make(v).digest for v in values}), len(values))

    def test_snapshot(self) -> None:
        """INV-003: later payload mutations do not change a recorded fingerprint."""
        payload = {"a": [1]}
        before = make(payload)
        payload["a"].append(2)
        self.assertEqual(before, make({"a": [1]}))
        self.assertNotEqual(before, make(payload))
        with self.assertRaises(FrozenInstanceError):
            before.key = KEY  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            KEY.namespace = "elsewhere"  # type: ignore[misc]

    def test_identity_boundaries(self) -> None:
        """SEC-QA-005."""
        for name, limit in (
            ("namespace", 128),
            ("provider", 64),
            ("provider_account", 256),
            ("idempotency_key", 256),
        ):
            replace(KEY, **{name: "x" * limit})
            for value in ("", " a", "a ", "a\n", "\ud800", "x" * (limit + 1), 42):
                with self.assertRaises(ValidationError):
                    replace(KEY, **{name: value})

    def test_invalid_values(self) -> None:
        for value in (
            float("nan"),
            float("inf"),
            float("-inf"),
            2**256,
            (1,),
            {1: True},
            "\ud800",
            b"raw",
        ):
            with self.assertRaises(ValidationError):
                make(value)
        make(2**256 - 1)

    def test_depth_and_cycles(self) -> None:
        """SEC-QA-007."""
        nested: list[object] = []
        for _ in range(31):
            nested = [nested]
        make(nested)
        with self.assertRaises(ValidationError):
            make([nested])
        cyclic: list[object] = []
        cyclic.append(cyclic)
        with self.assertRaises(ValidationError):
            make(cyclic)

    def test_resource_bounds(self) -> None:
        """SEC-QA-006. Encoded size includes JSON quotes."""
        make("a" * (1_048_576 - 2))
        for oversized in ("a" * 1_048_577, "\u1200" * 350_000, [None] * 100_000):
            with self.assertRaises(ValidationError):
                make(oversized)
        with self.assertRaises(ValidationError):
            make({}, params={"field": "x" * 65_536})

    def test_credential_fields_and_sanitized_errors(self) -> None:
        """SEC-QA-002. No raw rejected values in the error message."""
        for name in ("Authorization", "X-API-Key", "api-key", "access_token", "Cookie"):
            with self.assertRaises(ValidationError) as failure:
                make({"outer": [{name: "sensitive-input"}]})
            self.assertNotIn("sensitive-input", str(failure.exception))
        with self.assertRaises(ValidationError):
            make({}, target="https://user:password@example.org")
        self.assertNotIn("shop", repr(make({})))

    def test_malformed_identity_and_version(self) -> None:
        stored = make({})
        for version in (2, True):
            with self.assertRaises(ValidationError):
                replace(stored, version=version)
        for digest in ("", "0" * 63, "G" * 64):
            with self.assertRaises(ValidationError):
                replace(stored, digest=digest)
        with self.assertRaises(ValidationError):
            replace(stored, key=None)
        with self.assertRaises(ValidationError):
            stored.matches_submission(None)  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            make({}, key=None)  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            make({}, params=[])  # type: ignore[arg-type]
