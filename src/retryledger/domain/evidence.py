"""Reference-only intents and evidence binding. No dispatch or outcome authorization."""

from dataclasses import InitVar, dataclass, field
from datetime import UTC, datetime
from enum import Enum
from uuid import UUID

from retryledger.domain.errors import ValidationError
from retryledger.domain.identity import IntentIdentity, OperationKey, identify


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationIntent:
    """Snapshot a business request without keeping its payload or parameters."""

    key: InitVar[OperationKey]
    operation_type: str = field(repr=False)
    target: str = field(repr=False)
    payload: InitVar[object]
    parameters: InitVar[dict[str, object]]
    identity: IntentIdentity = field(init=False)

    def __post_init__(
        self, key: OperationKey, payload: object, parameters: dict[str, object]
    ) -> None:
        identity = identify(
            key,
            operation_type=self.operation_type,
            target=self.target,
            payload=payload,
            parameters=parameters,
        )
        object.__setattr__(self, "identity", identity)


class EvidenceSource(Enum):
    """Source classification from OSS-SAF-003, independent of the observed result."""

    RECEIPT = "E1"
    IDEMPOTENCY_RECORD = "E2"
    MATCHED_EFFECT = "E3"
    BUSINESS_KEY = "E4"
    INDIRECT_SEARCH = "E5"
    ASSUMPTION = "E6"


class Observation(Enum):
    """Provider observation before assessment of its authority and completeness."""

    COMPLETION = "completion"
    NONEXECUTION = "nonexecution"
    REPLAY_PROTECTION = "replay_protection"
    INCONCLUSIVE = "inconclusive"
    CONFLICTING = "conflicting"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceBinding:
    """Bind to the current operation revision and optionally one execution attempt."""

    operation_id: UUID
    identity: IntentIdentity
    revision: int
    attempt_id: UUID | None = None

    def __post_init__(self) -> None:
        if type(self.operation_id) is not UUID or self.operation_id.int == 0:
            raise ValidationError("Invalid operation identifier")
        if type(self.identity) is not IntentIdentity:
            raise ValidationError("Invalid intent identity")
        if type(self.revision) is not int or self.revision < 0:
            raise ValidationError("Invalid operation revision")
        if self.attempt_id is not None and (
            type(self.attempt_id) is not UUID or self.attempt_id.int == 0
        ):
            raise ValidationError("Invalid attempt identifier")


def _require_utc(value: datetime) -> None:
    if type(value) is not datetime or value.tzinfo is not UTC:
        raise ValidationError("Expected a datetime normalized to datetime.UTC")


@dataclass(frozen=True, slots=True, kw_only=True)
class OutcomeEvidence:
    """A classified observation. Its validity window is separate from replay retention.

    Construct only from a validated provider observation or a documented assumption.
    The trusted caller must establish time bounds. No raw receipts are retained.
    """

    binding: EvidenceBinding
    source: EvidenceSource
    observation: Observation
    observed_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        if type(self.binding) is not EvidenceBinding:
            raise ValidationError("Invalid evidence binding")
        if type(self.source) is not EvidenceSource or type(self.observation) is not Observation:
            raise ValidationError("Invalid evidence classification")
        _require_utc(self.observed_at)
        _require_utc(self.expires_at)
        if self.expires_at <= self.observed_at:
            raise ValidationError("Invalid evidence validity interval")

    def is_current_for(self, expected: EvidenceBinding, *, now: datetime) -> bool:
        """Check scope and time only. Even weak evidence can be current."""
        _require_utc(now)
        return (
            type(expected) is EvidenceBinding
            and self.binding == expected
            and self.observed_at <= now < self.expires_at
        )
