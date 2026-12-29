"""Public SDK names, loaded on demand so domain imports stay lightweight."""

from typing import TYPE_CHECKING

__all__ = [
    "Client",
    "Effect",
    "OperationResult",
    "RetryLedgerError",
    "Settings",
    "State",
    "explain",
]

if TYPE_CHECKING:
    from retryledger._guidance import explain
    from retryledger.config.settings import Settings
    from retryledger.domain.errors import RetryLedgerError
    from retryledger.domain.lifecycle import Effect, State
    from retryledger.domain.operation import OperationResult
    from retryledger.sdk import Client
else:
    from importlib import import_module

    _MODULES = {
        "Client": ".sdk",
        "Effect": ".domain.lifecycle",
        "OperationResult": ".domain.operation",
        "RetryLedgerError": ".domain.errors",
        "Settings": ".config.settings",
        "State": ".domain.lifecycle",
        "explain": "._guidance",
    }

    def __getattr__(name: str) -> object:
        """Resolve only the documented aliases, retaining their original identity."""
        if name not in _MODULES:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        value = getattr(import_module(_MODULES[name], __name__), name)
        globals()[name] = value
        return value
