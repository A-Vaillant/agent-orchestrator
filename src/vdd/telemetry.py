"""Telemetry store — sqlite-backed log of API calls for analysis."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .openrouter_client import CallRecord

_DB_DIR = Path.home() / ".local" / "share" / "vdd"
_DB_PATH = _DB_DIR / "telemetry.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS api_calls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp  TEXT    NOT NULL,
    model      TEXT    NOT NULL,
    duration_s REAL    NOT NULL,
    input_chars  INTEGER NOT NULL,
    output_chars INTEGER NOT NULL,
    mode       TEXT,
    session_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_api_calls_model ON api_calls(model);
CREATE INDEX IF NOT EXISTS idx_api_calls_timestamp ON api_calls(timestamp);
"""


class TelemetryStore:
    """Append-only sqlite store for API call telemetry.

    Opens (or creates) the database lazily on first write.
    Safe to instantiate even if the filesystem is read-only — writes
    will silently fail rather than crash the critique run.
    """

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path or _DB_PATH
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection | None:
        if self._conn is not None:
            return self._conn
        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self._db_path))
            self._conn.executescript(_SCHEMA)
            return self._conn
        except (OSError, sqlite3.Error):
            return None

    def record(
        self,
        call: CallRecord,
        *,
        mode: str | None = None,
        session_id: str | None = None,
    ) -> None:
        """Write a single call record to the database."""
        conn = self._connect()
        if conn is None:
            return
        try:
            conn.execute(
                "INSERT INTO api_calls (timestamp, model, duration_s, input_chars, output_chars, mode, session_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    datetime.now(timezone.utc).isoformat(),
                    call.model,
                    call.duration_s,
                    call.input_chars,
                    call.output_chars,
                    mode,
                    session_id,
                ),
            )
            conn.commit()
        except sqlite3.Error:
            pass

    def record_batch(
        self,
        calls: list[CallRecord],
        *,
        mode: str | None = None,
        session_id: str | None = None,
    ) -> None:
        """Write multiple call records in a single transaction."""
        conn = self._connect()
        if conn is None:
            return
        now = datetime.now(timezone.utc).isoformat()
        try:
            conn.executemany(
                "INSERT INTO api_calls (timestamp, model, duration_s, input_chars, output_chars, mode, session_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (now, c.model, c.duration_s, c.input_chars, c.output_chars, mode, session_id)
                    for c in calls
                ],
            )
            conn.commit()
        except sqlite3.Error:
            pass

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
