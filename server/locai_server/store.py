"""SQLite: settings and the download queue."""

import json
import sqlite3
import threading
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS downloads (
  id TEXT PRIMARY KEY, position INTEGER NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def _run(self, sql: str, values: tuple = ()) -> list:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def get(self, key: str, default=None):
        rows = self._run("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(rows[0][0]) if rows else default

    def set(self, key: str, value) -> None:
        self._run("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))

    def downloads(self) -> list[dict]:
        rows = self._run("SELECT id, state, data FROM downloads ORDER BY position")
        return [{**json.loads(data), "id": id, "state": state} for id, state, data in rows]

    def save_download(self, item: dict) -> None:
        data = {k: v for k, v in item.items() if k not in ("id", "state")}
        self._run(
            "INSERT INTO downloads VALUES (?, (SELECT COALESCE(MAX(position), 0) + 1 FROM downloads), ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET state = excluded.state, data = excluded.data",
            (item["id"], item["state"], json.dumps(data)),
        )

    def remove_download(self, id: str) -> None:
        self._run("DELETE FROM downloads WHERE id = ?", (id,))
