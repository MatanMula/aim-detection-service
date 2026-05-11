from __future__ import annotations

import sqlite3

from app import db
from app.models import Topic


def test_init_db_adds_meta_json_column_for_existing_table():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            route TEXT NOT NULL,
            prompt TEXT NOT NULL,
            result_json TEXT NOT NULL
        )
        """
    )
    conn.commit()

    db.init_db(conn)

    columns = conn.execute("PRAGMA table_info(logs)").fetchall()
    column_names = {row["name"] for row in columns}
    assert "meta_json" in column_names


def test_insert_and_fetch_logs_with_metadata():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)

    metadata = {"attempts": 2, "retries_used": 1, "failure_reason": None}
    db.insert_log(conn, route="detect", prompt="p", result=[Topic.health], metadata=metadata)

    rows = list(db.fetch_logs(conn, limit=10))
    assert len(rows) == 1
    _, route, prompt, result, meta = rows[0]
    assert route == "detect"
    assert prompt == "p"
    assert result == [Topic.health]
    assert meta["attempts"] == 2


def test_fetch_logs_handles_bad_json_gracefully():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    conn.execute(
        "INSERT INTO logs (ts, route, prompt, result_json, meta_json) VALUES (?, ?, ?, ?, ?)",
        ("2026-01-01T00:00:00+00:00", "detect", "p", "{bad", "[]"),
    )
    conn.commit()

    rows = list(db.fetch_logs(conn, limit=10))
    assert len(rows) == 1
    _, route, prompt, result, meta = rows[0]
    assert route == "detect"
    assert prompt == "p"
    assert result == []
    assert meta == {}
