"""Shared SQLite connection and attached-database hub."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading


def connect_database(path: Path) -> sqlite3.Connection:
    """Open a WAL-mode SQLite connection with the runtime pragmas applied."""

    connection = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


class DatabaseHub:
    """Shared attached SQLite connection used by runtime repositories."""

    def __init__(self, profile_path: Path, world_path: Path | None = None) -> None:
        self._connection = connect_database(profile_path)
        if world_path is not None:
            self._connection.execute("ATTACH DATABASE ? AS world", (str(world_path),))
            self._connection.execute("PRAGMA world.journal_mode = WAL")
        self._lock = threading.RLock()

    @property
    def connection(self):
        """Expose the shared connection for diagnostics such as statement tracing."""

        return self._connection

    @contextmanager
    def locked(self):
        """Yield the shared connection for a read-only critical section."""

        with self._lock:
            yield self._connection

    @contextmanager
    def transaction(self):
        """Yield the shared connection inside a BEGIN IMMEDIATE transaction."""

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                yield self._connection
            except Exception:
                self._connection.rollback()
                raise
            else:
                self._connection.commit()

    def close(self) -> None:
        """Close the shared runtime connection."""

        with self._lock:
            self._connection.close()
