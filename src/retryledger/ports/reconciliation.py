"""Read-only provider lookup and durable recovery discovery contracts."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from retryledger.domain.errors import ValidationError
from retryledger.domain.evidence import EvidenceBinding, OutcomeEvidence
from retryledger.domain.operation import Operation, ProviderReference
from retryledger.ports.provider import Capabilities
from retryledger.ports.storage import Ledger


@dataclass(frozen=True, slots=True, kw_only=True)
class LookupScope:
    """One trusted namespace and account-bound route for a recovery worker."""

    namespace: str = field(repr=False)
    route: Capabilities
    supported: bool

    def __post_init__(self) -> None:
        if (
            type(self.namespace) is not str
            or not self.namespace
            or type(self.route) is not Capabilities
            or type(self.supported) is not bool
        ):
            raise ValidationError("Invalid lookup scope")

    def matches(self, op: Operation) -> bool:
        key = op.intent.identity.key
        return (
            self.namespace == key.namespace
            and self.route.provider == key.provider
            and self.route.account == key.provider_account
            and self.route.operation_type == op.intent.operation_type
            and self.route.target == op.intent.target
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class LookupRequest:
    """Operation-wide investigation. Binding includes the live lookup revision."""

    scope: LookupScope
    binding: EvidenceBinding
    execution_ids: tuple[UUID, ...]
    lookup_id: UUID
    lease_expires_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class LookupReply:
    """The trusted adapter must verify identity, completeness and in-flight safety.

    covers_all_attempts means the observation covers every possible effect,
    including delayed requests. Absence or a single search hit is insufficient.
    """

    proof: OutcomeEvidence
    covers_all_attempts: bool = False
    reference: ProviderReference | None = field(default=None, repr=False)
    retry_after: str | None = field(default=None, repr=False)


class LookupProvider(Protocol):
    """Scope is local. Recheck credentials and lease at the read-only transport boundary."""

    def lookup_scope(self) -> LookupScope: ...

    def reconcile(self, request: LookupRequest) -> LookupReply: ...


class RecoveryLedger(Ledger, Protocol):
    def recovery_due(self, scope: LookupScope, *, at: datetime, limit: int) -> tuple[UUID, ...]: ...

    def require_lookup(self, expected: Operation) -> None: ...
