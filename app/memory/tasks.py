"""Task store."""
from __future__ import annotations
from app.memory.database import get_db

import shutil
import subprocess
import sys

def notify_desktop(summary: str, body: str = ""):
    from app.desktop.notifications import notify
    notify(f"Reminder: {summary}", body)
    # Audio chime for Jarvis alarm feel
    if sys.platform == "win32":
        from app.audio.sounds import play_wav_windows
        play_wav_windows("complete")
    elif shutil.which("paplay"):
        try:
            sound = "/usr/share/sounds/freedesktop/stereo/complete.oga"
            if Path(sound).exists():
                subprocess.Popen(["paplay", sound], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

class TaskStore:
    def create(self, title: str, description: str = "", due_at: str | None = None) -> int:
        conn = get_db()
        cur = conn.execute("INSERT INTO tasks(title, description, due_at) VALUES (?,?,?)", (title, description, due_at))
        conn.commit()
        task_id = cur.lastrowid
        notify_desktop("Task Created", f"{title} (Due: {due_at or 'No deadline'})")
        return task_id

    def list(self, limit: int = 50):
        conn = get_db()
        cur = conn.execute("SELECT * FROM tasks ORDER BY due_at IS NULL, due_at LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]

    def complete(self, task_id: int):
        conn = get_db()
        conn.execute("UPDATE tasks SET completed=1 WHERE id=?", (task_id,))
        conn.commit()
        notify_desktop("Task Completed", f"Task #{task_id} marked complete")

    def delete(self, task_id: int):
        conn = get_db()
        conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        conn.commit()
