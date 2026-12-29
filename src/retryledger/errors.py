"""Public exception aliases. Settings validation still uses Pydantic errors."""

from retryledger.application.execution import OutcomeUncommitted
from retryledger.application.recovery import ReconciliationError, RecoveryUncommitted
from retryledger.domain.errors import (
    OperationConflict,
    OperationError,
    RetryLedgerError,
    ValidationError,
)
from retryledger.infrastructure.providers._transport import ProviderError
from retryledger.ports.storage import (
    StaleSnapshot,
    StorageError,
    StorageIntegrityError,
    StorageUnavailable,
)

__all__ = [
    "OperationConflict",
    "OperationError",
    "OutcomeUncommitted",
    "ProviderError",
    "ReconciliationError",
    "RecoveryUncommitted",
    "RetryLedgerError",
    "StaleSnapshot",
    "StorageError",
    "StorageIntegrityError",
    "StorageUnavailable",
    "ValidationError",
]
