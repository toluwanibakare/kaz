"""Journal & note-keeping system for KAZ AI."""
from __future__ import annotations

import datetime
from pathlib import Path
from pydantic import BaseModel
from typing import Optional

from app.core.config import DATA_DIR

def _get_journal_dir() -> Path:
    d = DATA_DIR / "journals"
    d.mkdir(parents=True, exist_ok=True)
    return d

class AddJournalEntryArgs(BaseModel):
    entry: str
    category: str = "general"

class SearchJournalArgs(BaseModel):
    query: str = ""
    date: Optional[str] = None  # YYYY-MM-DD or 'today'

async def add_journal_entry(args: AddJournalEntryArgs) -> tuple[bool, str]:
    """Appends an entry to today's journal markdown file."""
    try:
        today_str = datetime.date.today().isoformat()
        now_time = datetime.datetime.now().strftime("%H:%M")
        j_dir = _get_journal_dir()
        file_path = j_dir / f"{today_str}.md"

        is_new = not file_path.exists()
        with open(file_path, "a", encoding="utf-8") as f:
            if is_new:
                f.write(f"# KAZ AI Journal — {today_str}\n\n")
            f.write(f"### [{now_time}] ({args.category.upper()})\n{args.entry.strip()}\n\n")

        # Also store in SQLite if database exists
        try:
            from app.memory.database import get_db
            conn = get_db()
            conn.execute(
                "CREATE TABLE IF NOT EXISTS journals (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, time TEXT, category TEXT, content TEXT)"
            )
            conn.execute(
                "INSERT INTO journals (date, time, category, content) VALUES (?, ?, ?, ?)",
                (today_str, now_time, args.category, args.entry.strip())
            )
            conn.commit()
            conn.close()
        except Exception:
            pass

        return True, f"Journal entry recorded in {file_path.name}."
    except Exception as e:
        return False, f"Failed to record journal: {e}"

async def search_journal_entries(args: SearchJournalArgs) -> tuple[bool, str]:
    """Reads journal entries by date or keyword query."""
    try:
        j_dir = _get_journal_dir()
        target_date = args.date.lower().strip() if args.date else ""
        if target_date == "today":
            target_date = datetime.date.today().isoformat()
        elif target_date == "yesterday":
            target_date = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

        if target_date:
            file_path = j_dir / f"{target_date}.md"
            if file_path.exists():
                return True, file_path.read_text(encoding="utf-8")
            return True, f"No journal entry found for date {target_date}."

        # Search across all journals for keyword
        results = []
        for file_path in sorted(j_dir.glob("*.md"), reverse=True):
            content = file_path.read_text(encoding="utf-8")
            if not args.query or args.query.lower() in content.lower():
                results.append(f"--- {file_path.name} ---\n{content}")

        if results:
            return True, "\n\n".join(results[:3])
        return True, "No matching journal entries found."
    except Exception as e:
        return False, f"Failed to search journal: {e}"
