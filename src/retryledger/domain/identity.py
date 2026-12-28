"""Scoped operation identity and versioned fingerprints for business inputs only.

Version 1 uses compact CPython JSON, sorted object keys, strict UTF-8 and
finite numbers. No Unicode normalization or numeric coercion is performed.
The SHA-256 input starts with retryledger.intent and a NUL, followed by
three frames (metadata array, payload, parameters). Each frame starts with
its four-byte unsigned big-endian byte length. Changing this requires a
new version. Unknown versions fail closed.

Callers supply stable logical target IDs and business values only. Keep
authentication and transport metadata separate. Reserved field checks
are a guardrail, not general secret detection. Never mutate inputs during
identification. Recompute against the actual request before dispatch.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Final

from retryledger.domain.errors import OperationConflict, ValidationError

_VERSION: Final = 1
_MAX_BYTES: Final = 1_048_576
_MAX_DEPTH: Final = 32
_MAX_NODES: Final = 100_000
_ROUTE = re.compile(r"[a-zA-Z0-9_./-]+")
_RESERVED = frozenset(
    {
        "accesstoken",
        "apikey",
        "authorization",
        "clientsecret",
        "cookie",
        "password",
        "privatekey",
        "proxyauthorization",
        "refreshtoken",
        "secret",
        "setcookie",
        "token",
        "xapikey",
    }
)


def _identifier(value: str, limit: int) -> None:
    if (
        type(value) is not str
        or not 1 <= len(value) <= limit
        or not value.isprintable()
        or value.strip() != value
    ):
        raise ValidationError("Invalid identity field")


@dataclass(frozen=True, slots=True)
class OperationKey:
    """Use exact component equality. Operation type belongs to the fingerprint."""

    namespace: str = field(repr=False)
    provider: str = field(repr=False)
    provider_account: str = field(repr=False)
    idempotency_key: str = field(repr=False)

    def __post_init__(self) -> None:
        _identifier(self.namespace, 128)
        _identifier(self.provider, 64)
        _identifier(self.provider_account, 256)
        _identifier(self.idempotency_key, 256)


@dataclass(frozen=True, slots=True)
class IntentIdentity:
    """Immutable comparison data. No reference to the input payload is retained."""

    key: OperationKey
    digest: str = field(repr=False)
    version: int = _VERSION

    def __post_init__(self) -> None:
        if type(self.key) is not OperationKey:
            raise ValidationError("Invalid operation key")
        if type(self.version) is not int or self.version != _VERSION:
            raise ValidationError("Unsupported fingerprint version")
        if type(self.digest) is not str or not re.fullmatch("[0-9a-f]{64}", self.digest):
            raise ValidationError("Invalid fingerprint")

    def matches_submission(self, incoming: IntentIdentity) -> bool:
        """True for identical submissions, False for distinct keys, raise on conflict."""
        if type(incoming) is not IntentIdentity:
            raise ValidationError("Expected an intent identity")
        if self.key != incoming.key:
            return False
        if self != incoming:
            raise OperationConflict("Scoped key is already bound to another intent")
        return True


def _business_json(value: object, limit: int) -> bytes:
    """Validate exact JSON types and bound traversal before encoding the input."""
    nodes = 0
    characters = 0

    def check_string(text: str) -> None:
        nonlocal characters
        characters += len(text)
        if characters > limit:
            raise ValidationError("Business input exceeds size limit")
        if any(0xD800 <= ord(char) <= 0xDFFF for char in text):
            raise ValidationError("Invalid Unicode input")

    def visit(item: object, depth: int) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > _MAX_NODES:
            raise ValidationError("Business input exceeds node limit")
        if item is None or type(item) is bool:
            return
        if type(item) is str:
            check_string(item)
        elif type(item) is int:
            if item.bit_length() > 256:
                raise ValidationError("Integer exceeds magnitude limit")
        elif type(item) is float:
            if not math.isfinite(item):
                raise ValidationError("Non-finite number")
        elif type(item) is list or type(item) is dict:
            if depth >= _MAX_DEPTH:
                raise ValidationError("Excessive nesting or cyclic input")
            if isinstance(item, list):
                for child in item:
                    visit(child, depth + 1)
            else:
                for name, child in item.items():
                    if type(name) is not str:
                        raise ValidationError("JSON object keys must be strings")
                    check_string(name)
                    if re.sub("[^a-z0-9]", "", name.lower()) in _RESERVED:
                        raise ValidationError("Reserved credential field")
                    visit(child, depth + 1)
        else:
            raise ValidationError("Unsupported business input type")

    visit(value, 0)
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    encoded = raw.encode("utf-8")
    if len(encoded) > limit:
        raise ValidationError("Business input exceeds encoded size limit")
    return encoded


def identify(
    key: OperationKey,
    *,
    operation_type: str,
    target: str,
    payload: object,
    parameters: dict[str, object],
) -> IntentIdentity:
    """Bind credential-free business inputs to a scoped key. Never authorize a write."""
    if type(key) is not OperationKey:
        raise ValidationError("Invalid operation key")
    _identifier(operation_type, 128)
    _identifier(target, 512)
    if not _ROUTE.fullmatch(target):
        raise ValidationError("Expected a logical target identifier")
    if type(parameters) is not dict:
        raise ValidationError("Expected business parameters")
    metadata = [
        _VERSION,
        key.namespace,
        key.provider,
        key.provider_account,
        key.idempotency_key,
        operation_type,
        target,
    ]
    header = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body = _business_json(payload, _MAX_BYTES)
    options = _business_json(parameters, 65_536)
    digest = hashlib.sha256()
    digest.update(b"retryledger.intent\x00")
    for part in (header, body, options):
        digest.update(len(part).to_bytes(4, "big"))
        digest.update(part)
    return IntentIdentity(key, digest.hexdigest())
