"""Notifications: shown in the KAZ HUD pill (Notice state). GNOME toasts only if notifications.desktop_toasts is true."""
from __future__ import annotations
import shutil
import subprocess
import sys

def notify(title: str, body: str = "", urgency: str = "normal") -> bool:
    from app.core.config import get_config
    from app.ui.bridge import send_state
    shown = send_state("notice", f"{title}: {body}" if body else title)
    if get_config().get("notifications.desktop_toasts", False) and sys.platform == "win32":
        from app.platform import get_platform_adapter
        get_platform_adapter().notify(title, body, urgency)
    elif get_config().get("notifications.desktop_toasts", False) and shutil.which("notify-send"):
        try:
            subprocess.Popen(["notify-send", "-u", urgency, title, body], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    if not shown:
        print(f"[NOTIFY] {title}: {body}")
    return shown
