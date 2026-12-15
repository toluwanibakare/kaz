"""KAZ.exe, the windowed program (no console). Opened with no arguments (Start Menu, double-click, sign-in) it starts
KAZ in the background with its tray icon, or wakes the KAZ that is already running. With arguments it is the same
as kaz-ai.exe, which is how KAZ starts its own windows and helpers (app/core/launch.py)."""
import sys

from app.main import main

if len(sys.argv) == 1:
    from app.core.control import daemon_running, send_command
    if daemon_running():
        send_command("wake")
        sys.exit(0)
    sys.argv += ["start", "--daemon"]
main()
