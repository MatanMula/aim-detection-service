from __future__ import annotations

import json
import random
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .models import Topic

_WRITE_LOCK = threading.Lock()
_WRITE_MAX_ATTEMPTS = 3
_WRITE_BASE_BACKOFF_SECONDS = 0.02


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            route TEXT NOT NULL,
            prompt TEXT NOT NULL,
            result_json TEXT NOT NULL
        )
        """
    )
    columns = conn.execute("PRAGMA table_info(logs)").fetchall()
    column_names = {row["name"] for row in columns}
    if "meta_json" not in column_names:
        conn.execute("ALTER TABLE logs ADD COLUMN meta_json TEXT")
    conn.commit()


def insert_log(
    conn: sqlite3.Connection,
    *,
    route: str,
    prompt: str,
    result: List[Topic],
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    # A single shared sqlite connection is used across worker threads.
    # Serialize writes to avoid transaction overlap on the same connection.
    with _WRITE_LOCK:
        for attempt in range(1, _WRITE_MAX_ATTEMPTS + 1):
            try:
                conn.execute(
                    "INSERT INTO logs (ts, route, prompt, result_json, meta_json) VALUES (?, ?, ?, ?, ?)",
                    (
                        _utc_now_iso(),
                        route,
                        prompt,
                        json.dumps([t.value for t in result]),
                        json.dumps(metadata or {}),
                    ),
                )
                conn.commit()
                return
            except sqlite3.OperationalError:
                # Reset transaction state before retrying.
                conn.rollback()
                if attempt >= _WRITE_MAX_ATTEMPTS:
                    raise
                backoff = _WRITE_BASE_BACKOFF_SECONDS * (2 ** (attempt - 1))
                jitter = random.uniform(0, 0.01)
                time.sleep(backoff + jitter)


def fetch_logs(
    conn: sqlite3.Connection, *, limit: int = 200
) -> Iterable[Tuple[str, str, str, List[Topic], Dict[str, Any]]]:
    rows = conn.execute(
        "SELECT ts, route, prompt, result_json, meta_json FROM logs ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()

    for r in rows:
        try:
            raw = json.loads(r["result_json"])
        except Exception:
            raw = []
        topics = [Topic(x) for x in raw if x in Topic._value2member_map_]
        try:
            metadata_raw = json.loads(r["meta_json"] or "{}")
            metadata = metadata_raw if isinstance(metadata_raw, dict) else {}
        except Exception:
            metadata = {}
        yield (r["ts"], r["route"], r["prompt"], topics, metadata)

