"""Single-hop JSON transport for trusted deployment-time routes."""

import ipaddress
import json
import math
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from threading import Lock
from urllib.parse import urlsplit

import httpx

from retryledger.domain.claims import require_utc
from retryledger.domain.errors import RetryLedgerError, ValidationError
from retryledger.domain.retry import retry_after_at

_MAX_RESPONSE = 4 * 1024 * 1024
_SECOND = timedelta(seconds=1)
_TIMEOUT = httpx.Timeout(connect=5, read=15, write=10, pool=5)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class ProviderError(RetryLedgerError):
    """Sanitized failure. Never infer nonexecution from a transport error."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Bearer:
    """Issued by the host for a verified portal or tenant and exact HTTPS origin."""

    origin: str = field(repr=False)
    account: str = field(repr=False)
    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Response:
    status: int | None
    data: object = field(default=None, repr=False)
    delay: str | None = field(default=None, repr=False)


def utc() -> datetime:
    return datetime.now(UTC)


def endpoint(url: str) -> tuple[str, str]:
    """Allow a fixed lower-case DNS origin and a literal absolute path only."""
    if (
        type(url) is not str
        or len(url) > 2048
        or not re.fullmatch(r"https://[a-z0-9.-]+/[a-zA-Z0-9_./~-]*", url)
    ):
        raise ValidationError("Expected a registered HTTPS endpoint")
    parts = urlsplit(url)
    labels = parts.netloc.split(".")
    if (
        len(labels) < 2
        or len(parts.netloc) > 253
        or not labels[-1].isalpha()
        or labels[-1] in ("localhost", "local", "internal", "home", "lan")
        or not all(_LABEL.fullmatch(label) for label in labels)
        or "//" in parts.path
        or any(piece in (".", "..") for piece in parts.path.split("/"))
    ):
        raise ValidationError("Invalid endpoint host or path")
    return "https://" + parts.netloc, parts.path


def _public(host: str) -> None:
    # Additional guard only. The host must enforce egress policy at connect time.
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not answers:
        raise ProviderError("No provider address")
    for answer in answers:
        ip = ipaddress.ip_address(str(answer[4][0]))
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ProviderError("Blocked provider address")


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Ambiguous JSON object")
    return values


def _invalid_number(_: str) -> object:
    raise ValueError("Invalid JSON number")


def _check_json(value: object, depth: int = 0) -> None:
    if isinstance(value, (list, dict)):
        if depth >= 32:
            raise ValueError("Excessive JSON nesting")
        for item in value.values() if isinstance(value, dict) else value:
            _check_json(item, depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite JSON number")


def parse(raw: bytes) -> object:
    value = json.loads(
        raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_number
    )
    _check_json(value)
    return value


def _body(response: httpx.Response, clock: Callable[[], datetime], expires: datetime) -> object:
    media = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if (
        media != "application/json"
        or response.headers.get("content-encoding", "identity") != "identity"
    ):
        return None
    header = response.headers.get("content-length")
    length = None
    if header is not None:
        if not re.fullmatch(r"[0-9]{1,10}", header) or "transfer-encoding" in response.headers:
            return None
        length = int(header)
        if length > _MAX_RESPONSE:
            return None
    content = bytearray()
    chunks = (response.content,) if response.is_stream_consumed else response.iter_raw()
    for chunk in chunks:
        if clock() >= expires or len(content) + len(chunk) > _MAX_RESPONSE:
            return None
        content.extend(chunk)
    if length is not None and length != len(content):
        return None
    return parse(bytes(content))


class Channel:
    """Own one HTTPX pool and one local cooldown. No cookies, redirects or implicit auth."""

    def __init__(
        self,
        origin: str,
        account: str,
        credentials: Callable[[], Bearer],
        clock: Callable[[], datetime],
        mock: httpx.MockTransport | None,
    ) -> None:
        if mock is not None and type(mock) is not httpx.MockTransport:
            raise ValidationError("Only HTTPX MockTransport is permitted for offline tests")
        self._origin = origin
        self._account = account
        self._credentials = credentials
        self._clock = clock
        self._mock = mock is not None
        self._transport: httpx.BaseTransport = mock or httpx.HTTPTransport(
            verify=True, trust_env=False, retries=0
        )
        self._until = datetime.min.replace(tzinfo=UTC)
        self._lock = Lock()
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._transport.close()

    def _headers(self) -> dict[str, str]:
        auth = self._credentials()
        if (
            type(auth) is not Bearer
            or auth.origin != self._origin
            or auth.account != self._account
            or type(auth.token) is not str
            or not re.fullmatch(r"[a-zA-Z0-9._~+/-]{1,4096}={0,2}", auth.token)
        ):
            raise ProviderError("Invalid account-bound credentials")
        return {
            "Authorization": "Bearer " + auth.token,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Accept-Encoding": "identity",
        }

    def _delay(self, response: httpx.Response) -> str | None:
        try:
            delay = response.headers["retry-after"]
        except KeyError:
            if response.status_code != 429:
                return None
            delay = "10"
        now = self._clock()
        try:
            deadline = retry_after_at(delay, received_at=now)
        except ValidationError:
            self._until = datetime.max.replace(tzinfo=UTC)
            return "invalid"
        self._until = max(self._until, deadline)
        return delay

    def post(
        self, path: str, body: bytes, expires: datetime, *, marker: str | None = None
    ) -> Response:
        with self._lock:
            try:
                now = self._clock()
                require_utc(now)
                require_utc(expires)
                if self._closed or now >= expires:
                    raise ProviderError("Unavailable transport or expired lease")
                if self._until == datetime.max.replace(tzinfo=UTC):
                    raise ProviderError("Invalid provider cooldown")
                if now < self._until:
                    wait = -((now - self._until) // _SECOND)
                    return Response(None, delay=str(wait))
                if endpoint(self._origin + path) != (self._origin, path):
                    raise ProviderError("Unregistered origin")
                headers = self._headers()
                if marker is not None:
                    headers["Idempotency-Key"] = marker
                request = httpx.Request(
                    "POST",
                    self._origin + path,
                    headers=headers,
                    content=body,
                    extensions={"timeout": _TIMEOUT.as_dict()},
                )
                if not self._mock:
                    _public(request.url.host)
                if self._clock() >= expires:
                    raise ProviderError("Lease expired before transmission")
                response = self._transport.handle_request(request)
                try:
                    if type(response.status_code) is not int:
                        raise ProviderError("Missing HTTP status")
                    delay = self._delay(response)
                    data = None
                    if response.status_code in (200, 201):
                        try:
                            data = _body(response, self._clock, expires)
                        except (ValueError, RecursionError, httpx.HTTPError):
                            data = None
                    return Response(response.status_code, data, delay)
                finally:
                    response.close()
            except Exception:
                raise ProviderError("Provider request unavailable or outcome uncertain") from None
