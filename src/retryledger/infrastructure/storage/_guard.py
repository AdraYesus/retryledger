"""Fail closed before using SQLite. All writers must use the same local path."""

import errno
import hashlib
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO
from uuid import uuid4

from retryledger.ports.storage import StorageIntegrityError, StorageUnavailable

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl


def _lock(file: IO[bytes], timeout_ms: int) -> None:
    deadline = time.monotonic() + timeout_ms / 1000
    # Windows locks a byte beyond the record to allow read-only inspection.
    file.seek(128)
    while True:
        try:
            if sys.platform == "win32":
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as error:
            left = deadline - time.monotonic()
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or left <= 0:
                raise StorageUnavailable("Ledger guard unavailable") from None
            time.sleep(min(left, 0.005))


def _record(identity: str, *, ready: bool) -> bytes:
    body = (b"+" if ready else b"!") + uuid4().hex.encode("ascii")
    return body + hashlib.sha256(identity.encode("ascii") + body).digest()


def _store(file: IO[bytes], data: bytes) -> None:
    file.seek(0)
    if file.write(data) != len(data):
        raise StorageUnavailable("Incomplete ledger guard write")
    file.flush()
    os.fsync(file.fileno())


def _decode(file: IO[bytes], identity: str) -> str | None:
    file.seek(0)
    data = file.read(66)
    if (
        len(data) != 65
        or data[:1] not in (b"+", b"!")
        or data[33:] != hashlib.sha256(identity.encode("ascii") + data[:33]).digest()
    ):
        raise StorageIntegrityError("Invalid ledger guard")
    return None if data[:1] == b"+" else data[1:33].decode("ascii")


class WriteFault(StorageUnavailable):
    """A SQLite capacity or I/O error that must leave the guard armed."""


class Guard:
    """The file stays in place. Closing its descriptor releases the writer lock."""

    def __init__(self, path: Path, identity: str, timeout: int) -> None:
        self.path = Path(str(path) + ".rlguard")
        self.identity = identity
        self.timeout = timeout

    def _check_path(self) -> None:
        if self.path.is_symlink() or (self.path.exists() and not self.path.is_file()):
            raise StorageIntegrityError("Unsafe ledger guard")

    def create(self, *, ready: bool) -> None:
        try:
            self._check_path()
            with self.path.open("xb") as file:
                _store(file, _record(self.identity, ready=ready))
        except OSError:
            raise StorageUnavailable("Cannot initialize ledger guard") from None

    def _clear(self, file: IO[bytes]) -> None:
        try:
            _store(file, _record(self.identity, ready=True))
        except (OSError, StorageUnavailable):
            # A failed flush may have left a readable ready record in the OS cache.
            _store(file, _record(self.identity, ready=False))
            raise

    def blocked(self) -> bool:
        """Conservative CLI snapshot. An active writer can also appear blocked."""
        try:
            self._check_path()
            with self.path.open("rb") as file:
                return _decode(file, self.identity) is not None
        except OSError:
            return True

    @contextmanager
    def locked(self) -> Iterator[IO[bytes]]:
        try:
            self._check_path()
            with self.path.open("r+b") as file:
                _lock(file, self.timeout)
                yield file
        except OSError:
            raise StorageUnavailable("Ledger guard unavailable") from None

    def incident(self) -> str | None:
        with self.locked() as file:
            return _decode(file, self.identity)

    @contextmanager
    def recovery(self, incident: str) -> Iterator[None]:
        with self.locked() as file:
            if type(incident) is not str or incident != _decode(file, self.identity):
                raise StorageUnavailable("No matching storage incident")
            yield
            self._clear(file)

    @contextmanager
    def writer(self, *, suspend: bool) -> Iterator[None]:
        with self.locked() as file:
            if _decode(file, self.identity) is not None:
                if not suspend:
                    raise StorageUnavailable("Ledger writes suspended")
                yield
                return
            _store(file, _record(self.identity, ready=False))
            try:
                yield
            except (WriteFault, OSError):
                raise
            except Exception:
                # A clean rollback (for example a stale claim) needs no intervention.
                self._clear(file)
                raise
            else:
                self._clear(file)
