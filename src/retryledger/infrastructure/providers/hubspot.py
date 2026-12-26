"""Account-bound HubSpot contact creation and lookup by a dedicated unique property."""

import json
import re
from collections.abc import Callable
from datetime import datetime

import httpx

from retryledger.domain.errors import ValidationError
from retryledger.domain.evidence import (
    EvidenceBinding,
    EvidenceSource,
    Observation,
    OperationIntent,
)
from retryledger.domain.identity import OperationKey
from retryledger.domain.operation import ProviderReference
from retryledger.infrastructure.providers._transport import Bearer, ProviderError, utc
from retryledger.infrastructure.providers.generic import _Adapter
from retryledger.ports.provider import Capabilities, Dispatch, Reply
from retryledger.ports.reconciliation import LookupReply, LookupRequest, LookupScope

_ORIGIN = "https://api.hubapi.com"
_PATH = "/crm/objects/2026-09/contacts"
_KEY = "retryledger_operation_id"
_DIGEST = "retryledger_fingerprint"


def _properties(payload: object) -> dict[str, str]:
    if type(payload) is not dict or set(payload) != {"properties"}:
        raise ValidationError("Expected contact properties only")
    values = payload["properties"]
    if type(values) is not dict or not all(
        type(k) is str
        and re.fullmatch(r"[a-z][a-z0-9_]{0,99}", k)
        and k not in (_KEY, _DIGEST)
        and type(v) is str
        for k, v in values.items()
    ):
        raise ValidationError("Invalid or reserved contact properties")
    if not any(values.get(k, "").strip() for k in ("email", "firstname", "lastname")):
        raise ValidationError("Missing contact identity")
    return dict(values)


def _match(binding: EvidenceBinding, record: object) -> ProviderReference | None:
    if type(record) is not dict or record.get("archived") is not False:
        return None
    props = record.get("properties")
    identifier = record.get("id")
    if (
        type(identifier) is not str
        or not re.fullmatch(r"[1-9][0-9]{0,39}", identifier)
        or type(props) is not dict
        or props.get(_KEY) != binding.operation_id.hex
        or props.get(_DIGEST) != binding.identity.digest
        or props.get("hs_object_id", identifier) != identifier
        or record.get("errors")
    ):
        return None
    return ProviderReference(binding=binding, value=identifier)


class HubSpotContacts(_Adapter):
    """The host must verify both managed properties and bind credentials to this portal."""

    def __init__(
        self,
        *,
        namespace: str,
        portal: str,
        credentials: Callable[[], Bearer],
        unique_property_verified: bool,
        clock: Callable[[], datetime] = utc,
        mock: httpx.MockTransport | None = None,
    ) -> None:
        if unique_property_verified is not True or not re.fullmatch(r"[1-9][0-9]{0,39}", portal):
            raise ValidationError("Expected a verified unique property and portal ID")
        route = Capabilities(
            provider="hubspot", account=portal, operation_type="create", target="contacts"
        )
        scope = LookupScope(namespace=namespace, route=route, supported=True)
        super().__init__(scope, _ORIGIN, credentials, clock, mock)

    def intent(self, key: OperationKey, payload: object) -> OperationIntent:
        op = super().intent(key, payload)
        _properties(payload)
        return op

    def execute(self, request: Dispatch) -> Reply:
        props = _properties(self._validate(request))
        binding = request.binding
        props[_KEY] = binding.operation_id.hex
        props[_DIGEST] = binding.identity.digest
        body = json.dumps({"properties": props}, ensure_ascii=False, separators=(",", ":")).encode()
        response = self._channel.post(_PATH, body, request.lease_expires_at)
        if response.status == 201:
            ref = _match(binding, response.data)
            if ref is not None:
                return self._reply(binding, response, Observation.COMPLETION, ref)
        return self._reply(binding, response)

    def reconcile(self, request: LookupRequest) -> LookupReply:
        binding = request.binding
        key = binding.identity.key
        if (
            request.scope != self._scope
            or binding.attempt_id is not None
            or key.provider != "hubspot"
            or key.provider_account != self._scope.route.account
            or key.namespace != self._scope.namespace
            or not request.execution_ids
        ):
            raise ProviderError("Invalid lookup scope")
        body = json.dumps(
            {
                "idProperty": _KEY,
                "properties": [_KEY, _DIGEST],
                "inputs": [{"id": binding.operation_id.hex}],
            }
        ).encode()
        response = self._channel.post(_PATH + "/batch/read", body, request.lease_expires_at)
        data = response.data
        result = Observation.INCONCLUSIVE
        reference = None
        if response.status == 207:
            result = Observation.PARTIAL
        elif response.status == 200 and type(data) is dict and data.get("status") == "COMPLETE":
            rows = data.get("results")
            if data.get("errors") or data.get("numErrors") or data.get("paging"):
                result = Observation.PARTIAL
            elif type(rows) is list and rows:
                if len(rows) == 1:
                    reference = _match(binding, rows[0])
                result = Observation.COMPLETION if reference else Observation.CONFLICTING
        source = EvidenceSource.MATCHED_EFFECT if reference else EvidenceSource.INDIRECT_SEARCH
        return LookupReply(
            proof=self._proof(binding, source, result),
            covers_all_attempts=reference is not None,
            reference=reference,
            retry_after=response.delay,
        )
