"""Data plans per network (SQLite): how much data a network's plan allows and when it renews.

Two kinds: monthly (renews on a day of the month, e.g. the 5th) or a bundle (N days from a start date, then it
ends until a new plan is set). alerted_period/alerted_pct remember the highest usage alert already given in the
current period, so each threshold fires once.
"""
from __future__ import annotations
import calendar
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from app.memory.database import get_db

_SCHEMA = """
CREATE TABLE IF NOT EXISTS data_plans (
    network TEXT PRIMARY KEY,
    limit_mb REAL NOT NULL,
    renew_day INTEGER,
    start_date TEXT,
    days INTEGER,
    alerted_period TEXT,
    alerted_pct INTEGER NOT NULL DEFAULT 0
);
"""


def _day_in(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def period(plan: dict, today: Optional[date] = None) -> tuple[date, date]:
    """(start, end) of the plan's current period; end is exclusive. A bundle that has ended keeps its last period."""
    today = today or date.today()
    if plan.get("renew_day"):
        d = plan["renew_day"]
        start = _day_in(today.year, today.month, d)
        if start > today:
            prev = (today.replace(day=1) - timedelta(days=1))
            start = _day_in(prev.year, prev.month, d)
        nxt = (start.replace(day=1) + timedelta(days=32)).replace(day=1)
        return start, _day_in(nxt.year, nxt.month, d)
    start = date.fromisoformat(plan["start_date"])
    return start, start + timedelta(days=int(plan["days"]))


class DataPlans:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path

    def _conn(self):
        conn = get_db(self.db_path)
        conn.executescript(_SCHEMA)
        return conn

    def set(self, network: str, limit_mb: float, renew_day: Optional[int] = None,
            start_date: Optional[date] = None, days: Optional[int] = None) -> None:
        """A new plan replaces the network's old one and resets its alerts."""
        conn = self._conn()
        try:
            with conn:
                conn.execute("INSERT OR REPLACE INTO data_plans (network, limit_mb, renew_day, start_date, days) "
                             "VALUES (?, ?, ?, ?, ?)", (network, float(limit_mb), renew_day,
                                                        start_date.isoformat() if start_date else None, days))
        finally:
            conn.close()

    def get(self, network: str) -> Optional[dict]:
        conn = self._conn()
        try:
            row = conn.execute("SELECT * FROM data_plans WHERE network = ?", (network,)).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    def remove(self, network: str) -> bool:
        conn = self._conn()
        try:
            with conn:
                return conn.execute("DELETE FROM data_plans WHERE network = ?", (network,)).rowcount > 0
        finally:
            conn.close()

    def mark_alerted(self, network: str, period_start: date, pct: int) -> None:
        conn = self._conn()
        try:
            with conn:
                conn.execute("UPDATE data_plans SET alerted_period = ?, alerted_pct = ? WHERE network = ?",
                             (period_start.isoformat(), int(pct), network))
        finally:
            conn.close()


def start_of(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time())
