"""Reject impossible snapshots even if an encoder recomputed their checksums."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from uuid import UUID

from retryledger.domain.claims import ClaimKind
from retryledger.domain.evidence import (
    EvidenceSource,
    Observation,
    OperationIntent,
    OutcomeEvidence,
)
from retryledger.domain.identity import OperationKey
from retryledger.domain.operation import Operation
from retryledger.infrastructure.storage._snapshot import Rows, encode, restore
from retryledger.ports.storage import StorageIntegrityError

NOW = datetime(2026, 12, 25, tzinfo=UTC)
OP = Operation(
    operation_id=UUID(int=1),
    correlation_id=UUID(int=2),
    intent=OperationIntent(
        key=OperationKey("example", "crm", "tenant", "test"),
        operation_type="create",
        target="orders",
        payload=None,
        parameters={},
    ),
    registered_at=NOW,
)


def start(op: Operation, lookup: bool = False) -> Operation:
    return op.start(
        kind=ClaimKind.RECONCILIATION if lookup else ClaimKind.EXECUTION,
        claim_id=UUID(int=10 + op.revision),
        worker_id=UUID(int=11),
        attempt_id=UUID(int=20 + op.revision),
        now=NOW,
        expires_at=NOW + timedelta(minutes=1),
    )


RUN = start(OP)
PROOF = OutcomeEvidence(
    binding=RUN.binding(),
    source=EvidenceSource.RECEIPT,
    observation=Observation.COMPLETION,
    observed_at=NOW,
    expires_at=NOW + timedelta(seconds=1),
)
DONE = RUN.finish(RUN.claim, now=NOW, proof=PROOF)
UNKNOWN = RUN.finish(RUN.claim, now=NOW)
LOOKUP = start(UNKNOWN, True)


class SnapshotValidationTests(TestCase):
    def reject(self, rows: Rows) -> None:
        with self.assertRaises(StorageIntegrityError):
            restore(rows, rows.checksum())

    def test_inconsistent_projections(self) -> None:
        for op, updates in (
            (OP, {"effect": "UNRESOLVED"}),
            (OP, {"state": "RETRYABLE"}),
            (OP, {"revision": 1}),
            (RUN, {"state": "RECONCILING"}),
            (RUN, {"state": "CANCELLED"}),
            (UNKNOWN, {"effect": "VERIFIED_NO_EFFECT"}),
            (UNKNOWN, {"state": "PENDING", "effect": "VERIFIED_NO_EFFECT"}),
            (DONE, {"effect": "UNRESOLVED"}),
            (DONE, {"state": "CONFIRMED"}),
            (DONE, {"state": "RETRY_SCHEDULED", "effect": "UNRESOLVED"}),
        ):
            rows = encode(op)
            self.reject(rows._replace(header=rows.header._replace(**updates)))
        rows = encode(RUN)
        self.reject(rows._replace(claim=None))
        self.reject(rows._replace(intent=(rows.intent[0], "create", "bad?", 1, rows.intent[4])))

    def test_active_claim_rejects_finished_attempt(self) -> None:
        execution = encode(RUN)
        self.reject(execution._replace(executions=encode(UNKNOWN).executions))
        lookup = encode(LOOKUP)
        finished = LOOKUP.finish(LOOKUP.claim, now=NOW)
        self.reject(lookup._replace(lookups=encode(finished).lookups))

    def test_event_gaps_and_fence_mismatch(self) -> None:
        rows = encode(RUN)
        a, b, c = rows.events
        self.reject(rows._replace(events=(b, c)))
        self.reject(rows._replace(events=(a, c)))
        self.reject(rows._replace(events=(a, b, (*c[:2], 9, *c[3:]))))
        exe = rows.executions[0]
        self.reject(rows._replace(executions=((exe[0], 2, *exe[2:]),)))
        details = json.loads(exe[-1])
        details[0][4] = 2
        self.reject(rows._replace(executions=((*exe[:-1], json.dumps(details)),)))

    def test_duplicate_interleaved_identifiers(self) -> None:
        rows = encode(LOOKUP)
        lookup = rows.lookups[0]
        prior = rows.executions[0]
        same_attempt = (*lookup[:2], prior[2], *lookup[3:])
        self.reject(rows._replace(lookups=(same_attempt,)))
        details = json.loads(lookup[-1])
        details[0][1] = prior[3]
        same_claim = (*lookup[:3], prior[3], json.dumps(details))
        self.reject(rows._replace(lookups=(same_claim,)))

    def test_expired_proof_and_unverified_reference(self) -> None:
        rows = encode(DONE)
        exe = rows.executions[0]
        details = json.loads(exe[-1])
        details[-1][3] = (NOW + timedelta(microseconds=1)).isoformat()
        self.reject(rows._replace(executions=((*exe[:-1], json.dumps(details)),)))
        proof = replace(PROOF, observation=Observation.NONEXECUTION)
        checked = RUN.finish(RUN.claim, now=NOW, proof=proof)
        self.reject(encode(checked)._replace(reference=(OP.operation_id.hex, "ref")))
