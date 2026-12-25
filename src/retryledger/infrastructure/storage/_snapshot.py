"""Closed v1 row format. No pickle, raw provider responses or request bodies.

Only the SQLite adapter calls the restoration path. Its digest catches accidental
row loss or drift, not an administrator with database write access.
"""

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, NamedTuple
from uuid import UUID

from retryledger.domain.claims import ClaimKind, ClaimSlot, OperationClaim, require_id, require_utc
from retryledger.domain.errors import RetryLedgerError
from retryledger.domain.evidence import (
    EvidenceBinding,
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import _ROUTE, IntentIdentity, OperationKey, _identifier
from retryledger.domain.lifecycle import AttemptOutcome, Effect, State
from retryledger.domain.operation import Operation, ProviderReference, _History
from retryledger.domain.records import (
    EventKind,
    OperationAttempt,
    OperationEvent,
    ReconciliationAttempt,
    ReconciliationOutcome,
)
from retryledger.domain.retry import RetryPolicy, RetrySchedule
from retryledger.ports.storage import StorageIntegrityError

type Row = tuple[Any, ...]
_TICK = timedelta(microseconds=1)


class Header(NamedTuple):
    operation_id: str
    namespace: str
    provider: str
    account: str
    business_key: str
    correlation_id: str
    policy: str
    state: str
    effect: str
    prior_effect: str
    revision: int
    fence: int
    created_at: str
    updated_at: str
    completed_at: str | None
    not_before: str | None
    schedule_at: str | None
    expires_at: str | None
    due_at: str | None
    attempts: int
    lookups: int


class Rows(NamedTuple):
    header: Header
    intent: Row
    claim: Row | None
    executions: tuple[Row, ...]
    lookups: tuple[Row, ...]
    events: tuple[Row, ...]
    reference: Row | None

    def checksum(self) -> str:
        return hashlib.sha256(_dump(self).encode()).hexdigest()


def _dump(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def stamp(value: datetime) -> str:
    require_utc(value)
    return value.isoformat(timespec="microseconds")


def _optional(value: datetime | None) -> str | None:
    return stamp(value) if value is not None else None


def _time(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    require_utc(value)
    return value


def scope(key: OperationKey) -> tuple[str, str, str, str]:
    return key.namespace, key.provider, key.provider_account, key.idempotency_key


def _lease(claim: OperationClaim) -> Row:
    return (
        claim.operation_id.hex,
        claim.claim_id.hex,
        claim.worker_id.hex,
        claim.kind.value,
        claim.fence,
        stamp(claim.claimed_at),
        stamp(claim.heartbeat_at),
        stamp(claim.expires_at),
    )


def _claim(row: Row) -> OperationClaim:
    oid, cid, worker, kind, fence, start, beat, end = row
    return OperationClaim(
        operation_id=UUID(oid),
        claim_id=UUID(cid),
        worker_id=UUID(worker),
        kind=ClaimKind(kind),
        fence=fence,
        claimed_at=_time(start),
        heartbeat_at=_time(beat),
        expires_at=_time(end),
    )


def _attempt(item: OperationAttempt | ReconciliationAttempt, proof: OutcomeEvidence | None) -> Row:
    record = None
    if proof is not None:
        record = (
            proof.binding.revision,
            proof.source.value,
            proof.observation.value,
            stamp(proof.observed_at),
            stamp(proof.expires_at),
        )
    details = (
        _lease(item.claim),
        stamp(item.started_at),
        _optional(item.finished_at),
        _lease(item.finished_under) if item.finished_under else None,
        item.outcome.name if item.outcome else None,
        record,
    )
    return (
        item.claim.operation_id.hex,
        item.sequence,
        item.attempt_id.hex,
        item.claim.claim_id.hex,
        _dump(details),
    )


def _encode_policy(policy: RetryPolicy) -> str:
    return _dump(
        (
            policy.max_attempts,
            policy.max_reconciliations,
            policy.initial_delay // _TICK,
            policy.multiplier,
            policy.cap // _TICK,
            policy.allow_protected_replay,
        )
    )


def _policy(text: str) -> RetryPolicy:
    attempts, lookups, delay, multiplier, cap, protected = json.loads(text)
    return RetryPolicy(
        max_attempts=attempts,
        max_reconciliations=lookups,
        initial_delay=timedelta(microseconds=delay),
        multiplier=multiplier,
        cap=timedelta(microseconds=cap),
        allow_protected_replay=protected,
    )


def _due(op: Operation) -> datetime | None:
    if op.claim is not None:
        return op.claim.expires_at
    if op.state in (State.PENDING, State.RETRYABLE, State.UNKNOWN, State.RETRY_SCHEDULED):
        return op.next_action_at or op._history.not_before or op.result.updated_at
    return None


def encode(op: Operation) -> Rows:
    h = op._history
    oid = op.operation_id.hex
    identity = op.intent.identity
    result = op.result
    header = Header(
        oid,
        *scope(identity.key),
        op.correlation_id.hex,
        _encode_policy(op.policy),
        op.state.name,
        op.effect.name,
        h.before_execution.name,
        op.revision,
        h.slot.last_fence,
        stamp(op.created_at),
        stamp(result.updated_at),
        _optional(result.completed_at),
        _optional(h.not_before),
        stamp(h.schedule.due_at) if h.schedule else None,
        stamp(h.schedule.expires_at) if h.schedule else None,
        _optional(_due(op)),
        len(op.attempts),
        len(op.reconciliations),
    )
    intent = (oid, op.intent.operation_type, op.intent.target, identity.version, identity.digest)
    proofs = {proof.binding.revision: proof for proof in op.evidence}
    by_attempt = {
        event.attempt_id: proofs.get(event.revision)
        for event in op.events
        if event.kind in (EventKind.EXECUTION_STARTED, EventKind.RECONCILIATION_STARTED)
    }
    events = tuple(
        (
            oid,
            event.sequence,
            event.revision,
            event.kind.value,
            stamp(event.occurred_at),
            event.attempt_id.hex if event.attempt_id else None,
        )
        for event in op.events
    )
    return Rows(
        header,
        intent,
        _lease(op.claim) if op.claim else None,
        tuple(_attempt(a, by_attempt[a.attempt_id]) for a in op.attempts),
        tuple(_attempt(a, by_attempt[a.attempt_id]) for a in op.reconciliations),
        events,
        (oid, result.reference.value) if result.reference else None,
    )


def _restore_intent(header: Header, row: Row) -> OperationIntent:
    _, action, target, version, digest = row
    key = OperationKey(header.namespace, header.provider, header.account, header.business_key)
    identity = IntentIdentity(key, digest, version)
    _identifier(action, 128)
    _identifier(target, 512)
    if not _ROUTE.fullmatch(target):
        raise ValueError
    # Payloads are unavailable by design. Never hash a substitute payload.
    intent = object.__new__(OperationIntent)
    object.__setattr__(intent, "identity", identity)
    object.__setattr__(intent, "operation_type", action)
    object.__setattr__(intent, "target", target)
    return intent


def _attempts(
    rows: tuple[Row, ...], identity: IntentIdentity, proofs: list[OutcomeEvidence], *, lookup: bool
) -> tuple[OperationAttempt | ReconciliationAttempt, ...]:
    items: list[OperationAttempt | ReconciliationAttempt] = []
    for index, (oid, sequence, aid, cid, data) in enumerate(rows, start=1):
        initial, started, ended, final, outcome, evidence = json.loads(data)
        claim = _claim(initial)
        if claim.claim_id.hex != cid or sequence != index or claim.operation_id.hex != oid:
            raise ValueError
        args: dict[str, Any] = {
            "claim": claim,
            "attempt_id": UUID(aid),
            "sequence": sequence,
            "started_at": _time(started),
            "finished_at": _time(ended) if ended else None,
            "finished_under": _claim(final) if final else None,
        }
        if lookup:
            result = ReconciliationOutcome[outcome] if outcome else None
            items.append(ReconciliationAttempt(**args, outcome=result))
        else:
            execution = AttemptOutcome[outcome] if outcome else None
            items.append(OperationAttempt(**args, outcome=execution))
        if evidence is not None:
            revision, source, observation, observed, expires = evidence
            proof = OutcomeEvidence(
                binding=EvidenceBinding(
                    operation_id=claim.operation_id,
                    identity=identity,
                    revision=revision,
                    attempt_id=None if lookup else UUID(aid),
                ),
                source=EvidenceSource(source),
                observation=Observation(observation),
                observed_at=_time(observed),
                expires_at=_time(expires),
            )
            if (
                not ended
                or proof.observed_at < _time(started)
                or not (proof.observed_at <= _time(ended) < proof.expires_at)
            ):
                raise ValueError
            proofs.append(proof)
    return tuple(items)


def _decode(rows: Rows) -> Operation:
    h = rows.header
    oid = UUID(h.operation_id)
    correlation = UUID(h.correlation_id)
    require_id(oid)
    require_id(correlation)
    intent = _restore_intent(h, rows.intent)
    proofs: list[OutcomeEvidence] = []
    executions = _attempts(rows.executions, intent.identity, proofs, lookup=False)
    lookups = _attempts(rows.lookups, intent.identity, proofs, lookup=True)
    proofs.sort(key=lambda p: p.binding.revision)
    events = tuple(
        OperationEvent(
            operation_id=oid,
            sequence=seq,
            revision=revision,
            kind=EventKind(kind),
            occurred_at=_time(at),
            attempt_id=UUID(aid) if aid else None,
        )
        for _, seq, revision, kind, at, aid in rows.events
    )
    slot = ClaimSlot(
        operation_id=oid, last_fence=h.fence, active=_claim(rows.claim) if rows.claim else None
    )
    plan = None
    if h.schedule_at and h.expires_at:
        plan = RetrySchedule(due_at=_time(h.schedule_at), expires_at=_time(h.expires_at))
    reference = None
    if rows.reference:
        if proofs[-1].observation is not Observation.COMPLETION:
            raise ValueError
        reference = ProviderReference(binding=proofs[-1].binding, value=rows.reference[1])
    history = _History(
        slot=slot,
        events=events,
        state=State[h.state],
        effect=Effect[h.effect],
        before_execution=Effect[h.prior_effect],
        attempts=tuple(a for a in executions if isinstance(a, OperationAttempt)),
        lookups=tuple(a for a in lookups if isinstance(a, ReconciliationAttempt)),
        evidence=tuple(proofs),
        reference=reference,
        not_before=_time(h.not_before) if h.not_before else None,
        schedule=plan,
    )
    op = object.__new__(Operation)
    object.__setattr__(op, "operation_id", oid)
    object.__setattr__(op, "correlation_id", correlation)
    object.__setattr__(op, "intent", intent)
    object.__setattr__(op, "policy", _policy(h.policy))
    object.__setattr__(op, "_history", history)
    return op


def _validate(op: Operation) -> None:
    events = op.events
    if events[0].kind is not EventKind.REGISTERED or events[0].revision != 0:
        raise ValueError
    for index, event in enumerate(events, 1):
        if event.sequence != index:
            raise ValueError
        if index > 1:
            prior = events[index - 2]
            delta = event.revision - prior.revision
            if event.occurred_at < prior.occurred_at or delta not in (0, 1):
                raise ValueError
    attempts: list[OperationAttempt | ReconciliationAttempt] = list(op.attempts)
    attempts.extend(op.reconciliations)
    if sorted(a.claim.fence for a in attempts) != list(range(1, len(attempts) + 1)):
        raise ValueError
    if len({a.attempt_id for a in attempts}) != len(attempts):
        raise ValueError
    if len({a.claim.claim_id for a in attempts}) != len(attempts):
        raise ValueError
    if op.state in (State.EXECUTING, State.RECONCILING):
        latest = max(attempts, key=lambda a: a.claim.fence)
        if (
            op.claim is None
            or latest.outcome is not None
            or not latest._matches(op.claim, op.claim.heartbeat_at)
        ):
            raise ValueError
        if (op.state is State.EXECUTING) != (op.claim.kind is ClaimKind.EXECUTION):
            raise ValueError
    elif op.claim is not None:
        raise ValueError
    if op.state is State.PENDING and (attempts or len(events) != 1):
        raise ValueError
    if op.state in (State.SUCCEEDED, State.CONFIRMED):
        if op.effect is not Effect.VERIFIED_COMPLETION or not op.evidence:
            raise ValueError
        last = op.evidence[-1]
        direct = op.state is State.SUCCEEDED
        allowed = (EvidenceSource.RECEIPT, EvidenceSource.MATCHED_EFFECT)
        if (
            last.observation is not Observation.COMPLETION
            or last.source not in allowed
            or (direct and last.source is not EvidenceSource.RECEIPT)
            or direct != (last.binding.attempt_id is not None)
        ):
            raise ValueError
    if (
        op.state in (State.FAILED, State.CANCELLED, State.PENDING)
        and op.effect is not Effect.VERIFIED_NO_EFFECT
    ):
        raise ValueError
    if (
        op.state in (State.UNKNOWN, State.RECONCILING, State.EXECUTING)
        and op.effect is not Effect.UNRESOLVED
    ):
        raise ValueError
    if op.state in (State.RETRYABLE, State.RETRY_SCHEDULED) and (
        not op.evidence or op.effect is Effect.VERIFIED_COMPLETION
    ):
        raise ValueError
    if op.state is State.RETRY_SCHEDULED and op._history.schedule is None:
        raise ValueError
    if len(op.attempts) > op.policy.max_attempts:
        raise ValueError
    if len(op.reconciliations) > op.policy.max_reconciliations:
        raise ValueError


def restore(rows: Rows, checksum: str) -> Operation:
    """Only return a complete snapshot after identity, structural and round-trip checks."""
    try:
        if rows.checksum() != checksum:
            raise ValueError
        op = _decode(rows)
        _validate(op)
        if encode(op) != rows:
            raise ValueError
        return op
    except (RetryLedgerError, LookupError, ValueError, TypeError, OverflowError, AttributeError):
        raise StorageIntegrityError("Invalid operation snapshot") from None
