"""Bounded retry timing and scoped provider checks. No clock reads or network I/O."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import format_datetime, parsedate_to_datetime
from secrets import randbelow

from retryledger.domain.claims import require_utc
from retryledger.domain.errors import OperationError, ValidationError
from retryledger.domain.evidence import EvidenceBinding

_TICK = timedelta(microseconds=1)
_HTTP_DATE = re.compile(
    r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), [0-9]{2} [A-Za-z]{3} [0-9]{4} "
    r"[0-9]{2}:[0-9]{2}:[0-9]{2} GMT"
)


def _add(now: datetime, delay: timedelta) -> datetime:
    try:
        return now + delay
    except OverflowError:
        raise ValidationError("Delay exceeds the supported clock range") from None


def retry_after_at(value: str, *, received_at: datetime) -> datetime:
    """Normalize delay-seconds or IMF-fixdate to a UTC lower bound.

    Unsupported forms must block automatic scheduling. Never clamp the
    provider's requested delay down to the local backoff cap.
    """
    require_utc(received_at)
    if type(value) is not str or len(value) > 128:
        raise ValidationError("Invalid Retry-After header")
    text = value.strip(" \t")
    if text.isascii() and text.isdecimal():
        seconds = int(text)
        if seconds > 999_999_999 * 86400:
            raise ValidationError("Unsupported Retry-After delay")
        return _add(received_at, timedelta(seconds=seconds))
    if _HTTP_DATE.fullmatch(text):
        try:
            deadline = parsedate_to_datetime(text)
        except (ValueError, OverflowError):
            raise ValidationError("Invalid Retry-After date") from None
        # The email parser accepts a weekday that disagrees with the date.
        if format_datetime(deadline, usegmt=True) != text:
            raise ValidationError("Inconsistent Retry-After date")
        return max(received_at, deadline)
    raise ValidationError("Unsupported Retry-After value")


@dataclass(frozen=True, slots=True, kw_only=True)
class RetryPolicy:
    """Execution budget includes the first attempt. Lookup budget spans the operation."""

    max_attempts: int = 3
    max_reconciliations: int = 5
    initial_delay: timedelta = timedelta(seconds=1)
    multiplier: int = 2
    cap: timedelta = timedelta(seconds=60)
    allow_protected_replay: bool = False

    def __post_init__(self) -> None:
        for limit in (self.max_attempts, self.max_reconciliations):
            if type(limit) is not int or not 1 <= limit <= 20:
                raise ValidationError("Attempt limits must be integers from 1 to 20")
        if type(self.multiplier) is not int or not 1 <= self.multiplier <= 100:
            raise ValidationError("Backoff multiplier must be an integer from 1 to 100")
        if (
            type(self.initial_delay) is not timedelta
            or type(self.cap) is not timedelta
            or not timedelta(0) < self.initial_delay <= self.cap
        ):
            raise ValidationError("Invalid backoff interval")
        if type(self.allow_protected_replay) is not bool:
            raise ValidationError("Expected an explicit replay policy")

    def due_at(
        self,
        *,
        attempts: int,
        now: datetime,
        not_before: datetime | None = None,
        draw: Callable[[int], int] = randbelow,
    ) -> datetime:
        """Full jitter on [0, capped delay] in microseconds, sampled once per plan."""
        require_utc(now)
        if type(attempts) is not int or not 1 <= attempts < self.max_attempts:
            raise OperationError("No retry available at this attempt count")
        if not_before is not None:
            require_utc(not_before)
        bound = (self.initial_delay // _TICK) * self.multiplier ** (attempts - 1)
        ceiling = min(self.cap // _TICK, bound)
        sample = draw(ceiling + 1)
        if type(sample) is not int or not 0 <= sample <= ceiling:
            raise ValidationError("Invalid jitter sample")
        due = _add(now, _TICK * sample)
        return max(due, not_before) if not_before is not None else due


@dataclass(frozen=True, slots=True, kw_only=True)
class RetryCheck:
    """Trusted adapter assessment for this specific revision and execution ID.

    The adapter checks retryability, current account, policy and possible
    concurrent writes. For protected replay it must also attest that the same
    provider key is retained and that delayed or overlapping requests are safe.
    This value cannot establish nonexecution or resolve an uncertain effect.
    """

    binding: EvidenceBinding
    checked_at: datetime
    valid_until: datetime
    retry_permitted: bool
    in_flight_safe: bool
    retained_until: datetime | None = None

    def __post_init__(self) -> None:
        if type(self.binding) is not EvidenceBinding or self.binding.attempt_id is None:
            raise ValidationError("Retry check requires an execution binding")
        require_utc(self.checked_at)
        require_utc(self.valid_until)
        if self.valid_until <= self.checked_at:
            raise ValidationError("Empty retry assessment interval")
        if type(self.retry_permitted) is not bool or type(self.in_flight_safe) is not bool:
            raise ValidationError("Invalid retry assessment")
        if self.retained_until is not None:
            require_utc(self.retained_until)

    def deadline(
        self,
        *,
        expected: EvidenceBinding,
        since: datetime,
        now: datetime,
        protected: bool,
    ) -> datetime:
        """Reject stale checks, revocations and absent replay guarantees."""
        require_utc(since)
        require_utc(now)
        if (
            self.binding != expected
            or not since <= self.checked_at <= now < self.valid_until
            or not self.retry_permitted
            or not self.in_flight_safe
        ):
            raise OperationError("Current retry assessment rejected")
        if protected:
            if self.retained_until is None or self.retained_until <= now:
                raise OperationError("Missing or expired provider retention")
            return min(self.retained_until, self.valid_until)
        return self.valid_until


@dataclass(frozen=True, slots=True, kw_only=True)
class RetrySchedule:
    """The authorization window is half open. A later check can only shorten it."""

    due_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        require_utc(self.due_at)
        require_utc(self.expires_at)
        if self.due_at >= self.expires_at:
            raise OperationError("No eligible dispatch time before expiry")

    def require_due(self, *, now: datetime) -> None:
        require_utc(now)
        if not self.due_at <= now < self.expires_at:
            raise OperationError("Retry outside the authorized interval")
