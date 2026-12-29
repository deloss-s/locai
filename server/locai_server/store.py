"""SQLite: settings, the download queue, chats and images."""

import json
import sqlite3
import threading
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS downloads (
  id TEXT PRIMARY KEY, position INTEGER NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, model_id TEXT, settings TEXT NOT NULL, updated REAL NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats (id) ON DELETE CASCADE,
  position INTEGER NOT NULL, content TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS images (id TEXT PRIMARY KEY, created REAL NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS messages_by_chat ON messages (chat_id, position);
"""


class Store:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.create_function("fold", 1, str.casefold, deterministic=True)  # LIKE only folds English letters
        self._db.executescript(_SCHEMA)
        if "pinned" not in [column[1] for column in self._db.execute("PRAGMA table_info(chats)")]:  # before 0.2.0
            self._db.execute("ALTER TABLE chats ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")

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

    def images(self) -> list[dict]:
        return [json.loads(data) for (data,) in self._run("SELECT data FROM images ORDER BY created")]

    def save_image(self, item: dict) -> None:
        self._run("INSERT OR REPLACE INTO images VALUES (?, ?, ?)", (item["id"], item["created"], json.dumps(item)))

    def delete_image(self, id: str) -> None:
        self._run("DELETE FROM images WHERE id = ?", (id,))

    def chats(self, search: str) -> list[dict]:
        rows = self._run(
            "SELECT id, title, updated, pinned FROM chats WHERE ?1 = '' OR instr(fold(title), ?1) OR EXISTS "
            "(SELECT 1 FROM messages WHERE chat_id = chats.id AND instr(fold(content), ?1)) ORDER BY pinned DESC, updated DESC",
            (search,),
        )
        return [{"id": id, "title": title, "updated": updated, "pinned": bool(pin)} for id, title, updated, pin in rows]

    def chat(self, id: str) -> dict | None:
        rows = self._run("SELECT title, model_id, settings FROM chats WHERE id = ?", (id,))
        if not rows:
            return None
        title, model_id, settings = rows[0]
        return {"id": id, "title": title, "model_id": model_id, "settings": json.loads(settings)}

    def save_chat(self, chat: dict, touch: bool = False) -> None:
        self._run(
            "INSERT INTO chats (id, title, model_id, settings, updated) VALUES (?1, ?2, ?3, ?4, ?5) ON CONFLICT (id) DO UPDATE SET title = ?2, model_id = ?3, "
            "settings = ?4, updated = CASE WHEN ?6 THEN ?5 ELSE updated END",
            (chat["id"], chat["title"], chat["model_id"], json.dumps(chat["settings"]), time.time(), touch),
        )

    def pin_chat(self, id: str, pinned: bool) -> None:
        self._run("UPDATE chats SET pinned = ? WHERE id = ?", (pinned, id))

    def delete_chat(self, id: str) -> None:
        self._run("DELETE FROM chats WHERE id = ?", (id,))

    def messages(self, chat_id: str) -> list[dict]:
        rows = self._run("SELECT id, content, data FROM messages WHERE chat_id = ? ORDER BY position", (chat_id,))
        return [{"id": id, "content": content, **json.loads(data)} for id, content, data in rows]

    @staticmethod
    def _message(message: dict) -> tuple[str, str]:
        data = {k: v for k, v in message.items() if k not in ("id", "content")}
        return message["content"], json.dumps(data)

    def replace_messages(self, chat_id: str, messages: list[dict]) -> None:
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
                self._db.executemany(
                    "INSERT INTO messages VALUES (?, ?, ?, ?, ?)",
                    [(m["id"], chat_id, i, *self._message(m)) for i, m in enumerate(messages)],
                )
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def save_message(self, message: dict) -> None:
        self._run("UPDATE messages SET content = ?, data = ? WHERE id = ?", (*self._message(message), message["id"]))

    def stop_unfinished(self, states: tuple[str, ...]) -> None:
        """Answers that were being made when the app went away keep their text."""
        marks = ", ".join("?" * len(states))
        self._run(
            "UPDATE messages SET data = json_set(data, '$.state', 'stopped') "
            f"WHERE json_extract(data, '$.state') IN ({marks})",
            states,
        )
