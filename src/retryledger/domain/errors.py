"""Domain errors with messages safe for callers to display."""


class RetryLedgerError(Exception):
    """Base class for RetryLedger failures."""


class ValidationError(RetryLedgerError):
    """Input violates an identity or intent contract."""


class OperationError(RetryLedgerError):
    """An operation constraint blocked the request."""


class OperationConflict(OperationError):
    """The scoped key already identifies a different intent."""
