"""Fixed-route JSON POST adapter and shared provider boundary."""

from collections.abc import Callable
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Self

import httpx

from retryledger.domain.errors import ValidationError
from retryledger.domain.evidence import (
    EvidenceBinding,
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey
from retryledger.domain.operation import Operation, ProviderReference
from retryledger.domain.retry import RetryCheck
from retryledger.infrastructure.providers._transport import (
    Bearer,
    Channel,
    ProviderError,
    Response,
    endpoint,
    parse,
    utc,
)
from retryledger.ports.provider import Assessment, Capabilities, Dispatch, Reply
from retryledger.ports.reconciliation import LookupReply, LookupRequest, LookupScope


class _Adapter:
    def __init__(
        self,
        scope: LookupScope,
        origin: str,
        credentials: Callable[[], Bearer],
        clock: Callable[[], datetime],
        mock: httpx.MockTransport | None,
    ) -> None:
        self._scope = scope
        self._clock = clock
        self._channel = Channel(origin, scope.route.account, credentials, clock, mock)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._channel.close()

    def capabilities(self) -> Capabilities:
        return self._scope.route

    def lookup_scope(self) -> LookupScope:
        return self._scope

    def intent(self, key: OperationKey, payload: object) -> OperationIntent:
        route = self.capabilities()
        if (
            key.namespace != self._scope.namespace
            or key.provider != route.provider
            or key.provider_account != route.account
        ):
            raise ValidationError("Unexpected provider identity")
        return OperationIntent(
            key=key,
            operation_type=route.operation_type,
            target=route.target,
            payload=payload,
            parameters={},
        )

    def _validate(self, request: Dispatch) -> object:
        binding = request.binding
        if (
            request.route != self.capabilities()
            or binding.attempt_id is None
            or request.arrival_deadline is not None
            or request.parameters_json != b"{}"
            or len(request.payload_json) > 1_048_576
        ):
            raise ProviderError("Invalid dispatch scope")
        try:
            payload = parse(request.payload_json)
        except (ValueError, RecursionError):
            raise ProviderError("Invalid business JSON") from None
        if self.intent(binding.identity.key, payload).identity != binding.identity:
            raise ProviderError("Payload fingerprint mismatch")
        return payload

    def assess(self, operation: Operation) -> Assessment:
        """Only an unexpired nonexecution receipt permits another attempt."""
        now = self._clock()
        proof = operation.evidence[-1] if operation.evidence else None
        safe = (
            self._scope.matches(operation)
            and proof is not None
            and proof.source is EvidenceSource.RECEIPT
            and proof.observation is Observation.NONEXECUTION
            and proof.observed_at <= now < proof.expires_at
        )
        return Assessment(
            RetryCheck(
                binding=operation.retry_binding(),
                checked_at=now,
                valid_until=now + timedelta(minutes=5),
                retry_permitted=safe,
                in_flight_safe=safe,
            )
        )

    def _proof(
        self, binding: EvidenceBinding, source: EvidenceSource, observation: Observation
    ) -> OutcomeEvidence:
        now = self._clock()
        return OutcomeEvidence(
            binding=binding,
            source=source,
            observation=observation,
            observed_at=now,
            expires_at=now + timedelta(minutes=10),
        )

    def _reply(
        self,
        binding: EvidenceBinding,
        response: Response,
        observation: Observation | None = None,
        reference: ProviderReference | None = None,
    ) -> Reply:
        if response.status is None:
            # The local cooldown prevented transmission. No remote status proves this.
            observation = Observation.NONEXECUTION
        return Reply(
            status=response.status,
            proof=self._proof(binding, EvidenceSource.RECEIPT, observation)
            if observation
            else None,
            reference=reference,
            retry_after=response.delay,
        )


class GenericHTTP(_Adapter):
    """One configured HTTPS endpoint. Only an explicit correlated receipt can settle it."""

    def __init__(
        self,
        *,
        namespace: str,
        account: str,
        url: str,
        credentials: Callable[[], Bearer],
        clock: Callable[[], datetime] = utc,
        mock: httpx.MockTransport | None = None,
    ) -> None:
        origin, self._path = endpoint(url)
        route = Capabilities(
            provider="http",
            account=account,
            operation_type="POST",
            target="endpoint/" + sha256(url.encode()).hexdigest(),
        )
        scope = LookupScope(namespace=namespace, route=route, supported=False)
        super().__init__(scope, origin, credentials, clock, mock)

    def execute(self, request: Dispatch) -> Reply:
        self._validate(request)
        binding = request.binding
        marker = binding.identity.digest
        response = self._channel.post(
            self._path, request.payload_json, request.lease_expires_at, marker=marker
        )
        if response.status in (200, 201) and response.data == {
            "status": "completed",
            "idempotency_key": marker,
        }:
            return self._reply(binding, response, Observation.COMPLETION)
        return self._reply(binding, response)

    def reconcile(self, request: LookupRequest) -> LookupReply:
        raise ProviderError("Generic HTTP has no authoritative lookup")
