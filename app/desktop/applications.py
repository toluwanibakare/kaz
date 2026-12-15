"""Application manager — open/focus/check with Wayland/GNOME safe methods."""
from __future__ import annotations
import subprocess
import shutil
import shlex
import sys
import yaml
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
IS_WINDOWS = sys.platform == "win32"  # Windows open/close/check live in app/desktop/windows_apps.py

class ApplicationManager:
    def __init__(self, registry_path: Optional[Path] = None):
        self.registry_path = registry_path or PROJECT_ROOT / "config" / "applications.yaml"
        self.apps = self._load()

    def _load(self) -> dict:
        if not self.registry_path.exists():
            return {}
        with open(self.registry_path) as f:
            data = yaml.safe_load(f) or {}
        return data.get("applications", {})

    def resolve(self, name: str) -> Optional[dict]:
        low = name.lower().strip()
        for app_id, info in self.apps.items():
            if low == app_id.lower():
                return {"id": app_id, **info}
            for alias in info.get("aliases", []):
                if low == alias.lower():
                    return {"id": app_id, **info}

        # Dynamic search in .desktop files
        desktop_dirs = [
            Path("/usr/share/applications"),
            Path.home() / ".local" / "share" / "applications",
            Path("/var/lib/snapd/desktop/applications"),
            Path.home() / ".local" / "bin",
        ]
        for d in desktop_dirs:
            if not d.exists():
                continue
            # Search .desktop files
            for dt_file in d.glob("*.desktop"):
                try:
                    content = dt_file.read_text(errors="ignore")
                    app_name = ""
                    exec_cmd = ""
                    for line in content.splitlines():
                        if line.startswith("Name=") and not app_name:
                            app_name = line.split("=", 1)[1].strip()
                        elif line.startswith("Exec=") and not exec_cmd:
                            exec_cmd = line.split("=", 1)[1].strip().split("%")[0].strip()
                    if app_name and (low in app_name.lower() or low in dt_file.stem.lower()):
                        if exec_cmd:
                            return {"id": dt_file.stem, "command": exec_cmd, "name": app_name}
                except Exception:
                    pass

        # check executable in PATH or ~/.local/bin/
        local_bin = Path.home() / ".local" / "bin" / low
        if local_bin.exists():
            return {"id": low, "command": str(local_bin), "name": low}
        if shutil.which(low):
            return {"id": low, "command": low, "name": low}
        if low in ("spotify", "music") and shutil.which("flatpak"):
            return {"id": "spotify", "command": "flatpak run com.spotify.Client", "name": "Spotify"}

        return None

    def is_installed(self, command: str) -> bool:
        if IS_WINDOWS:
            from app.desktop import windows_apps
            return windows_apps.is_installed(command, self.resolve(command))
        base = shlex.split(command)[0]
        if base in ("xdg-open", "flatpak"):
            return shutil.which(base) is not None
        return shutil.which(base) is not None

    def is_running(self, command: str) -> bool:
        if IS_WINDOWS:
            from app.desktop import windows_apps
            return windows_apps.is_running(command, self.resolve(command))
        base = shlex.split(command)[0]
        try:
            out = subprocess.check_output(["pgrep", "-f", base], text=True)
            return bool(out.strip())
        except subprocess.CalledProcessError:
            return False
        except Exception:
            return False

    async def open(self, name: str) -> tuple[bool, str]:
        info = self.resolve(name)
        if IS_WINDOWS:
            from app.desktop import windows_apps
            return windows_apps.open_app(name, info)
        if info:
            cmd = info["command"]
        else:
            # Try direct
            cmd = name

        base_cmd = shlex.split(cmd)[0]
        if not self.is_installed(cmd) and base_cmd != "xdg-open":
            hint = info.get("install_hint", "") if info else ""
            return False, f"Application '{name}' (command '{base_cmd}') not found. {hint}".strip()

        try:
            # Use gio launch / gtk-launch / xdg-open via subprocess Popen (non-blocking)
            # For Wayland, rely on desktop launcher
            subprocess.Popen(shlex.split(cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return True, f"Opening {name} via '{cmd}'."
        except Exception as e:
            return False, f"Failed to open {name}: {e}"

    async def close(self, name: str) -> tuple[bool, str]:
        info = self.resolve(name)
        if IS_WINDOWS:
            from app.desktop import windows_apps
            return windows_apps.close_app(name, info)
        cmd = info["command"] if info else name
        base = shlex.split(cmd)[0]
        try:
            subprocess.run(["pkill", "-f", base], check=False)
            return True, f"Closed {name}."
        except Exception as e:
            return False, str(e)
