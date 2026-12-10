"""Calendar and Schedule Store — SQLite backend for events and meetings."""
from __future__ import annotations
import datetime
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from app.memory.database import get_db

def _init_calendar_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS calendar_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            start_time TEXT NOT NULL,
            end_time TEXT DEFAULT '',
            location TEXT DEFAULT '',
            reminder_minutes INTEGER DEFAULT 15,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()

_init_calendar_db()

def _ensure_reminded_column():
    """Older databases predate the `reminded` flag (added so the scheduler never re-fires the same reminder)."""
    conn = get_db()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(calendar_events)").fetchall()]
    if "reminded" not in cols:
        conn.execute("ALTER TABLE calendar_events ADD COLUMN reminded INTEGER DEFAULT 0")
        conn.commit()

_ensure_reminded_column()

def _ensure_external_uid_column():
    """Add external_uid for idempotent ICS/CalDAV feed upserts."""
    conn = get_db()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(calendar_events)").fetchall()]
    if "external_uid" not in cols:
        conn.execute("ALTER TABLE calendar_events ADD COLUMN external_uid TEXT DEFAULT ''")
        conn.commit()

_ensure_external_uid_column()

def parse_event_datetime(text: str) -> datetime.datetime | None:
    """Best-effort parse of the free-text `start_time` TMB or the LLM wrote ("Today at 3 PM", "tomorrow 9am",
    "2026-09-26 15:00", ...) into a real datetime, so the reminder scheduler knows exactly when to fire. Returns
    None if it genuinely can't be parsed — callers must treat that as "no reminder possible", never guess."""
    from dateutil import parser as dateutil_parser
    now = datetime.datetime.now()
    t = text.strip().lower()
    base_date = now.date()
    if "tomorrow" in t:
        base_date = now.date() + datetime.timedelta(days=1)
        t = t.replace("tomorrow", "").strip()
    elif "today" in t:
        t = t.replace("today", "").strip()
    if not t:
        return None   # just "today"/"tomorrow" with no time at all: nothing to schedule a reminder against
    default = datetime.datetime.combine(base_date, datetime.time(0, 0))
    try:
        return dateutil_parser.parse(t, default=default, fuzzy=True)
    except Exception:
        return None

def notify_calendar(title: str, start_time: str, body: str = ""):
    from app.desktop.notifications import notify
    notify(f"Calendar: {title}", f"Time: {start_time} {body}".strip(), urgency="critical")
    if sys.platform == "win32":
        from app.audio.sounds import play_wav_windows
        play_wav_windows("alert")
    elif shutil.which("paplay"):
        try:
            sound = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"
            if not Path(sound).exists():
                sound = "/usr/share/sounds/freedesktop/stereo/complete.oga"
            if Path(sound).exists():
                subprocess.Popen(["paplay", sound], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

class CalendarStore:
    def add_event(self, title: str, start_time: str, description: str = "", location: str = "") -> int:
        conn = get_db()
        cur = conn.execute(
            "INSERT INTO calendar_events(title, description, start_time, location) VALUES (?,?,?,?)",
            (title, description, start_time, location)
        )
        conn.commit()
        event_id = cur.lastrowid
        notify_calendar(title, start_time, f"Location: {location or 'N/A'}")
        return event_id

    def get_today_events(self) -> list[dict]:
        conn = get_db()
        today_str = datetime.date.today().isoformat()
        cur = conn.execute(
            "SELECT * FROM calendar_events WHERE start_time LIKE ? OR start_time >= ? ORDER BY start_time ASC",
            (f"{today_str}%", today_str)
        )
        return [dict(r) for r in cur.fetchall()]

    def get_all_upcoming(self, limit: int = 20) -> list[dict]:
        conn = get_db()
        cur = conn.execute("SELECT * FROM calendar_events ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]

    def delete_event(self, event_id: int):
        conn = get_db()
        conn.execute("DELETE FROM calendar_events WHERE id=?", (event_id,))
        conn.commit()

    def update_event_time(self, event_id: int, start_time: str):
        conn = get_db()
        conn.execute("UPDATE calendar_events SET start_time=? WHERE id=?", (start_time, event_id))
        conn.commit()

    def update_latest_event_time(self, start_time: str) -> str:
        conn = get_db()
        cur = conn.execute("SELECT id, title FROM calendar_events ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        if row:
            e_id, title = row[0], row[1]
            conn.execute("UPDATE calendar_events SET start_time=? WHERE id=?", (start_time, e_id))
            conn.commit()
            notify_calendar(title, start_time, "Reminder time updated.")
            return title
        return ""

    def get_unreminded(self) -> list[dict]:
        conn = get_db()
        cur = conn.execute("SELECT * FROM calendar_events WHERE reminded = 0 OR reminded IS NULL")
        return [dict(r) for r in cur.fetchall()]

    def mark_reminded(self, event_id: int):
        conn = get_db()
        conn.execute("UPDATE calendar_events SET reminded = 1 WHERE id = ?", (event_id,))
        conn.commit()

    def clear_today_events(self) -> int:
        conn = get_db()
        today_str = datetime.date.today().isoformat()
        cur = conn.execute(
            "DELETE FROM calendar_events WHERE start_time LIKE ? OR start_time >= ?",
            (f"{today_str}%", today_str)
        )
        conn.commit()
        return cur.rowcount

    def clear_all_events(self) -> int:
        conn = get_db()
        cur = conn.execute("DELETE FROM calendar_events")
        conn.commit()
        return cur.rowcount

    def upsert_synced_event(
        self,
        external_uid: str,
        title: str,
        start_time: str,
        end_time: str = "",
        description: str = "",
        location: str = "",
    ) -> tuple[int, bool]:
        conn = get_db()
        row = conn.execute(
            "SELECT id, start_time FROM calendar_events WHERE external_uid = ? LIMIT 1",
            (external_uid,),
        ).fetchone()
        if row:
            event_id, prev_start = row[0], row[1]
            reminded_sql = ", reminded = 0" if prev_start != start_time else ""
            conn.execute(
                f"UPDATE calendar_events SET title=?, description=?, start_time=?, end_time=?, location=?{reminded_sql} WHERE id=?",
                (title, description, start_time, end_time, location, event_id),
            )
            conn.commit()
            return event_id, False

        cur = conn.execute(
            "INSERT INTO calendar_events(title, description, start_time, end_time, location, external_uid) VALUES (?,?,?,?,?,?)",
            (title, description, start_time, end_time, location, external_uid),
        )
        conn.commit()
        return cur.lastrowid, True


def _unescape_ics_text(value: str) -> str:
    return (
        value.replace("\\\\", "\\")
        .replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .strip()
    )


def _parse_ics_dt(raw_key: str, raw_val: str) -> str | None:
    from dateutil import parser as dateutil_parser

    val = raw_val.strip()
    if not val:
        return None
    is_date_only = "VALUE=DATE" in raw_key.upper() or (len(val) == 8 and val.isdigit())
    try:
        dt = dateutil_parser.parse(val)
    except Exception:
        return None
    if is_date_only:
        return dt.strftime("%Y-%m-%d")
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M")


def parse_ics_events(ics_text: str) -> list[dict]:
    """Parse VEVENT blocks from an ICS/CalDAV payload into normalized event dicts."""
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    events: list[dict] = []
    current: dict | None = None

    for raw_line in unfolded.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            current = {}
            continue
        if upper == "END:VEVENT":
            if current and current.get("title") and current.get("start_time"):
                if not current.get("uid"):
                    current["uid"] = f"ics:{current['title']}:{current['start_time']}"
                events.append(current)
            current = None
            continue
        if current is None or ":" not in line:
            continue

        key_part, _, value = line.partition(":")
        prop = key_part.split(";", 1)[0].upper()
        if prop == "UID":
            current["uid"] = value.strip()
        elif prop == "SUMMARY":
            current["title"] = _unescape_ics_text(value)
        elif prop == "DESCRIPTION":
            current["description"] = _unescape_ics_text(value)
        elif prop == "LOCATION":
            current["location"] = _unescape_ics_text(value)
        elif prop == "DTSTART":
            parsed = _parse_ics_dt(key_part, value)
            if parsed:
                current["start_time"] = parsed
        elif prop == "DTEND":
            parsed = _parse_ics_dt(key_part, value)
            if parsed:
                current["end_time"] = parsed

    return events


async def sync_ics_feed(url: str, store: CalendarStore | None = None) -> tuple[int, int, int]:
    """Fetch an ICS/CalDAV feed and upsert VEVENTs into CalendarStore."""
    import httpx

    user = os.environ.get("CALENDAR_ICS_USER", "").strip()
    password = os.environ.get("CALENDAR_ICS_PASSWORD", "").strip()
    auth = (user, password) if (user and password) else None
    headers = {"Accept": "text/calendar, application/xml, text/xml;q=0.9, */*;q=0.8"}

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url, auth=auth, headers=headers)
        resp.raise_for_status()
        payload = resp.text

    events = parse_ics_events(payload)
    target_store = store or CalendarStore()
    inserted = 0
    updated = 0
    for ev in events:
        _, created = target_store.upsert_synced_event(
            external_uid=ev["uid"],
            title=ev["title"],
            start_time=ev["start_time"],
            end_time=ev.get("end_time", ""),
            description=ev.get("description", ""),
            location=ev.get("location", ""),
        )
        if created:
            inserted += 1
        else:
            updated += 1
    return inserted, updated, len(events)

async def _fire_reminder(event: dict):
    from app.remote.push import notify
    title, when, loc = event["title"], event.get("start_time", ""), event.get("location", "")
    where = f" at {loc}" if loc else ""
    msg = f"{title}{where}, {when}"
    notify_calendar(title, when, f"Location: {loc or 'N/A'}")   # local HUD/overlay notice, same as on creation
    await notify("Upcoming event", msg, tag=f"kaz-calendar-{event['id']}")

async def watch_calendar_reminders(poll_seconds: float = 60.0):
    """Runs forever: the only place that actually fires a calendar reminder at the right time — previously an event
    was only ever announced once, at creation, never again when it was actually about to start."""
    import asyncio
    import logging
    log = logging.getLogger("kaz-ai.calendar")
    store = CalendarStore()
    while True:
        await asyncio.sleep(poll_seconds)
        try:
            now = datetime.datetime.now()
            for event in store.get_unreminded():
                when = parse_event_datetime(event.get("start_time", ""))
                if when is None:
                    continue   # can't schedule what we can't parse; leave it unreminded rather than guess
                lead = datetime.timedelta(minutes=event.get("reminder_minutes") or 15)
                if now < when - lead:
                    continue   # not due yet
                store.mark_reminded(event["id"])
                if now > when + datetime.timedelta(hours=2):
                    continue   # the daemon was off / asleep through it: too stale to announce now, just stop tracking it
                await _fire_reminder(event)
        except Exception:
            log.exception("Calendar reminder check failed")
