"""Synchronous execution port for trusted, account-bound adapters."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from retryledger.domain.evidence import EvidenceBinding, OperationIntent, OutcomeEvidence
from retryledger.domain.operation import Operation, ProviderReference
from retryledger.domain.retry import RetryCheck


@dataclass(frozen=True, slots=True)
class Inputs:
    """Runtime business data. The caller owns it until resolution completes."""

    payload: object = field(repr=False)
    parameters: dict[str, object] = field(default_factory=dict, repr=False)


type Resolver = Callable[[OperationIntent], Inputs | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class Capabilities:
    """One registered route. A changing account must invalidate the binding."""

    provider: str = field(repr=False)
    account: str = field(repr=False)
    operation_type: str = field(repr=False)
    target: str = field(repr=False)
    protected_replay: bool = False


@dataclass(frozen=True, slots=True)
class Assessment:
    """Fresh local authorization. Bound actual arrival for protected writes."""

    check: RetryCheck
    arrival_deadline: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Dispatch:
    """Immutable business JSON. Credentials belong exclusively to the adapter."""

    binding: EvidenceBinding
    route: Capabilities = field(repr=False)
    payload_json: bytes = field(repr=False)
    parameters_json: bytes = field(repr=False)
    lease_expires_at: datetime
    arrival_deadline: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Reply:
    """Classified receipt only. No raw response, headers or exception messages.

    Status None means no HTTP response. Only a verified pre-transmission
    failure can establish nonexecution in that case.
    """

    status: int | None
    proof: OutcomeEvidence | None = None
    reference: ProviderReference | None = field(default=None, repr=False)
    retry_after: str | None = field(default=None, repr=False)


class ExecutionProvider(Protocol):
    """Local checks are side-effect free. Only execute may contact the provider.

    Revalidate the route and arrival bound before transmission. Use the scoped
    provider key, disable automatic redirects and retries, and send at most once.
    """

    def capabilities(self) -> Capabilities: ...

    def assess(self, operation: Operation) -> Assessment: ...

    def execute(self, request: Dispatch) -> Reply: ...
