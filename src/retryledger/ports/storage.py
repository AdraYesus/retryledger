"""Synchronous ledger port. No provider calls, raw payloads or general snapshot writes."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Protocol
from uuid import UUID

from retryledger.domain.claims import ClaimKind, OperationClaim
from retryledger.domain.errors import RetryLedgerError
from retryledger.domain.evidence import OutcomeEvidence
from retryledger.domain.identity import OperationKey
from retryledger.domain.operation import Operation, ProviderReference
from retryledger.domain.records import EventKind
from retryledger.domain.retry import RetryCheck


class StorageError(RetryLedgerError):
    """Persistence failed. Do not dispatch or infer the outcome of an external call."""


class StorageUnavailable(StorageError):
    """The ledger is unavailable, busy or suspended."""


class StorageIntegrityError(StorageError):
    """A schema, constraint or stored invariant was violated."""


class StaleSnapshot(StorageError):
    """Reload before evaluating any further action."""


@dataclass(frozen=True, slots=True)
class Registration:
    operation: Operation
    created: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Start:
    kind: ClaimKind
    claim_id: UUID
    worker_id: UUID
    attempt_id: UUID
    expires_at: datetime
    check: RetryCheck | None = None


@dataclass(frozen=True, slots=True)
class Renew:
    claim: OperationClaim
    expires_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class Finish:
    claim: OperationClaim
    proof: OutcomeEvidence | None = None
    reference: ProviderReference | None = None
    retry_after: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Schedule:
    check: RetryCheck


class Action(Enum):
    EXPIRE = "expire"
    EXPIRE_RETRY = "expire_retry"
    CANCEL = "cancel"
    REQUEST_REVIEW = "request_review"


type Change = Start | Renew | Finish | Schedule | Action


class Ledger(Protocol):
    def register(self, candidate: Operation) -> Registration: ...

    def get(self, operation_id: UUID) -> Operation | None: ...

    def find(self, key: OperationKey) -> Operation | None: ...

    def apply(self, expected: Operation, change: Change) -> Operation: ...

    def require_dispatch(
        self,
        expected: Operation,
        claim: OperationClaim,
        *,
        key: OperationKey,
        operation_type: str,
        target: str,
        payload: object,
        parameters: dict[str, object],
        check: RetryCheck | None = None,
        arrival_deadline: datetime | None = None,
    ) -> None: ...

    def due(self, *, at: datetime, limit: int = 100) -> tuple[UUID, ...]: ...

    def submissions(self, operation_id: UUID) -> tuple[EventKind, ...]: ...
