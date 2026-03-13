"""Tests for the telemetry sqlite store."""

import sqlite3

import pytest

from vdd.openrouter_client import CallRecord
from vdd.telemetry import TelemetryStore


def _make_record(**overrides) -> CallRecord:
    defaults = {
        "model": "test/model",
        "duration_s": 1.23,
        "input_chars": 5000,
        "output_chars": 1000,
    }
    defaults.update(overrides)
    return CallRecord(**defaults)


class TestTelemetryStore:
    def test_record_single(self, tmp_path) -> None:
        store = TelemetryStore(db_path=tmp_path / "test.db")
        store.record(_make_record(), mode="code")
        store.close()

        conn = sqlite3.connect(str(tmp_path / "test.db"))
        rows = conn.execute("SELECT * FROM api_calls").fetchall()
        conn.close()
        assert len(rows) == 1
        assert rows[0][2] == "test/model"  # model column
        assert rows[0][3] == 1.23          # duration_s
        assert rows[0][6] == "code"        # mode

    def test_record_batch(self, tmp_path) -> None:
        store = TelemetryStore(db_path=tmp_path / "test.db")
        calls = [
            _make_record(model="model/a", duration_s=1.0),
            _make_record(model="model/b", duration_s=2.0),
            _make_record(model="model/c", duration_s=3.0),
        ]
        store.record_batch(calls, mode="diff", session_id="abc123")
        store.close()

        conn = sqlite3.connect(str(tmp_path / "test.db"))
        rows = conn.execute("SELECT model, duration_s, mode, session_id FROM api_calls ORDER BY id").fetchall()
        conn.close()
        assert len(rows) == 3
        assert rows[0] == ("model/a", 1.0, "diff", "abc123")
        assert rows[2] == ("model/c", 3.0, "diff", "abc123")

    def test_accumulates_across_sessions(self, tmp_path) -> None:
        db = tmp_path / "test.db"
        store1 = TelemetryStore(db_path=db)
        store1.record(_make_record(model="first"))
        store1.close()

        store2 = TelemetryStore(db_path=db)
        store2.record(_make_record(model="second"))
        store2.close()

        conn = sqlite3.connect(str(db))
        count = conn.execute("SELECT COUNT(*) FROM api_calls").fetchone()[0]
        conn.close()
        assert count == 2

    def test_mode_and_session_nullable(self, tmp_path) -> None:
        store = TelemetryStore(db_path=tmp_path / "test.db")
        store.record(_make_record())  # no mode or session_id
        store.close()

        conn = sqlite3.connect(str(tmp_path / "test.db"))
        row = conn.execute("SELECT mode, session_id FROM api_calls").fetchone()
        conn.close()
        assert row == (None, None)

    def test_readonly_filesystem_doesnt_crash(self, tmp_path) -> None:
        # Point at a path we can't create
        store = TelemetryStore(db_path=tmp_path / "nope" / "nope" / "nope" / "test.db")
        # Should silently fail, not raise
        store.record(_make_record())
        store.close()

    def test_timestamp_is_iso_utc(self, tmp_path) -> None:
        store = TelemetryStore(db_path=tmp_path / "test.db")
        store.record(_make_record())
        store.close()

        conn = sqlite3.connect(str(tmp_path / "test.db"))
        ts = conn.execute("SELECT timestamp FROM api_calls").fetchone()[0]
        conn.close()
        assert "T" in ts  # ISO format
        assert ts.endswith("+00:00") or ts.endswith("Z")  # UTC

    def test_schema_has_indexes(self, tmp_path) -> None:
        store = TelemetryStore(db_path=tmp_path / "test.db")
        store.record(_make_record())

        conn = store._conn
        indexes = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='api_calls'"
        ).fetchall()
        store.close()
        index_names = {row[0] for row in indexes}
        assert "idx_api_calls_model" in index_names
        assert "idx_api_calls_timestamp" in index_names
