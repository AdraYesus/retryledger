"""Unit tests for reference-only requests and conservative evidence scope."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from unittest import TestCase
from uuid import UUID

from retryledger.domain.errors import ValidationError
from retryledger.domain.evidence import (
    EvidenceBinding,
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey

KEY = OperationKey("store", "crm", "account-a", "create-1")
START = datetime(2026, 12, 25, tzinfo=UTC)
END = START + timedelta(seconds=5)


def intent(key: OperationKey = KEY, payload: object = None) -> OperationIntent:
    return OperationIntent(
        key=key, operation_type="create", target="contacts", payload=payload, parameters={}
    )


SCOPE = EvidenceBinding(operation_id=UUID(int=1), identity=intent().identity, revision=2)
RECORD = OutcomeEvidence(
    binding=SCOPE,
    source=EvidenceSource.IDEMPOTENCY_RECORD,
    observation=Observation.REPLAY_PROTECTION,
    observed_at=START,
    expires_at=END,
)


class EvidenceTests(TestCase):
    def test_reference_only(self) -> None:
        """SEC-QA-003: request data must not live on the intent snapshot."""
        payload = {"name": "example"}
        params = {"flag": True}
        item = OperationIntent(
            key=KEY, operation_type="create", target="contacts", payload=payload, parameters=params
        )
        before = item.identity
        payload.clear()
        params.clear()
        self.assertEqual(item.identity, before)
        self.assertNotEqual(item.identity, intent(payload={}).identity)
        for name in ("payload", "parameters"):
            self.assertFalse(hasattr(item, name))
        for value in ("example", "flag", "account-a", "contacts", before.digest):
            self.assertNotIn(value, repr(item))

    def test_frozen(self) -> None:
        for obj, name in (
            (intent(), "target"),
            (SCOPE, "revision"),
            (RECORD, "observation"),
        ):
            with self.assertRaises(FrozenInstanceError):
                setattr(obj, name, None)

    def test_scope_mismatches(self) -> None:
        """CLR-001: mismatched account, key, fingerprint, UUID or revision."""
        for other in (
            replace(SCOPE, operation_id=UUID(int=2)),
            replace(SCOPE, revision=3),
            replace(SCOPE, identity=intent(replace(KEY, provider_account="account-b")).identity),
            replace(SCOPE, identity=intent(replace(KEY, idempotency_key="create-2")).identity),
            replace(SCOPE, identity=intent(payload={}).identity),
        ):
            self.assertFalse(RECORD.is_current_for(other, now=START))

    def test_attempt_scope_is_exact(self) -> None:
        one = replace(SCOPE, attempt_id=UUID(int=7))
        two = replace(SCOPE, attempt_id=UUID(int=8))
        receipt = replace(RECORD, binding=one)
        self.assertTrue(receipt.is_current_for(one, now=START))
        self.assertFalse(receipt.is_current_for(two, now=START))
        self.assertFalse(receipt.is_current_for(SCOPE, now=START))
        self.assertFalse(RECORD.is_current_for(one, now=START))

    def test_time_boundaries(self) -> None:
        tick = timedelta(microseconds=1)
        self.assertFalse(RECORD.is_current_for(SCOPE, now=START - tick))
        self.assertTrue(RECORD.is_current_for(SCOPE, now=START))
        self.assertTrue(RECORD.is_current_for(SCOPE, now=END - tick))
        self.assertFalse(RECORD.is_current_for(SCOPE, now=END))
        self.assertFalse(RECORD.is_current_for(SCOPE, now=END + tick))

    def test_invalid_clocks(self) -> None:
        for value in (START.replace(tzinfo=None), START.astimezone(timezone(timedelta(hours=3)))):
            with self.assertRaises(ValidationError):
                RECORD.is_current_for(SCOPE, now=value)
            with self.assertRaises(ValidationError):
                replace(RECORD, observed_at=value)
            with self.assertRaises(ValidationError):
                replace(RECORD, expires_at=value)
        for end in (START, START - timedelta(seconds=1)):
            with self.assertRaises(ValidationError):
                replace(RECORD, expires_at=end)

    def test_invalid_binding(self) -> None:
        for name, value in (
            ("operation_id", UUID(int=0)),
            ("operation_id", "id"),
            ("identity", None),
            ("revision", True),
            ("revision", -1),
            ("attempt_id", UUID(int=0)),
            ("attempt_id", "id"),
        ):
            with self.assertRaises(ValidationError):
                replace(SCOPE, **{name: value})

    def test_invalid_record(self) -> None:
        for name in ("binding", "source", "observation"):
            with self.assertRaises(ValidationError):
                replace(RECORD, **{name: "invalid"})

    def test_freshness_does_not_change_observation(self) -> None:
        for source in EvidenceSource:
            record = replace(RECORD, source=source, observation=Observation.INCONCLUSIVE)
            self.assertTrue(record.is_current_for(SCOPE, now=START))
            self.assertIs(record.observation, Observation.INCONCLUSIVE)
