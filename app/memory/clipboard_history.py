"""Clipboard history: text the user copied, newest first, kept on this PC only (SQLite).

Item numbers are positions in the newest-first list (1 = the latest copy), so "copy number 3" means the
third most recent. Repeats of the latest item are skipped, and the list is trimmed to max_items and max_days.
"""
from __future__ import annotations
from pathlib import Path
from typing import Optional

from app.memory.database import get_db

MAX_CHARS = 20000   # one huge copy (a whole log file) must not bloat the database

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clipboard_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_clipboard_history_created ON clipboard_history(created_at);
"""


class ClipboardHistory:
    def __init__(self, db_path: Optional[Path] = None, max_items: int = 200, max_days: int = 7):
        self.db_path = db_path
        self.max_items = max_items
        self.max_days = max_days

    def _conn(self):
        conn = get_db(self.db_path)
        conn.executescript(_SCHEMA)
        return conn

    def add(self, text: str) -> bool:
        """Store a copy. False for blank text or a repeat of the latest item."""
        text = text[:MAX_CHARS]
        if not text.strip():
            return False
        conn = self._conn()
        try:
            last = conn.execute("SELECT text FROM clipboard_history ORDER BY id DESC LIMIT 1").fetchone()
            if last and last["text"] == text:
                return False
            with conn:
                conn.execute("INSERT INTO clipboard_history (text) VALUES (?)", (text,))
                conn.execute("DELETE FROM clipboard_history WHERE created_at < datetime('now', ?)",
                             (f"-{int(self.max_days)} days",))
                conn.execute("DELETE FROM clipboard_history WHERE id NOT IN "
                             "(SELECT id FROM clipboard_history ORDER BY id DESC LIMIT ?)", (int(self.max_items),))
            return True
        finally:
            conn.close()

    def recent(self, limit: Optional[int] = None) -> list[dict]:
        """Newest first: [{"n", "text", "created_at"}], n being the item number."""
        conn = self._conn()
        try:
            rows = conn.execute("SELECT text, created_at FROM clipboard_history WHERE created_at >= datetime('now', ?) "
                                "ORDER BY id DESC LIMIT ?", (f"-{int(self.max_days)} days", int(limit or self.max_items))).fetchall()
        finally:
            conn.close()
        return [{"n": i, "text": r["text"], "created_at": r["created_at"]} for i, r in enumerate(rows, 1)]

    def search(self, query: str) -> list[dict]:
        """Items containing the query (case-insensitive), keeping their item numbers."""
        q = query.lower().strip()
        return [item for item in self.recent() if q in item["text"].lower()] if q else []

    def get(self, n: int) -> Optional[dict]:
        items = self.recent(n)
        return items[n - 1] if 1 <= n <= len(items) else None

    def clear(self) -> int:
        conn = self._conn()
        try:
            with conn:
                return conn.execute("DELETE FROM clipboard_history").rowcount
        finally:
            conn.close()
