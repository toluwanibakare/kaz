"""Open, close and check apps on Windows. Start Menu shortcuts are the Windows counterpart of the Linux
.desktop search in applications.py: names and aliases from config/applications.yaml are matched against
shortcut names, then PATH, then Windows' own App Paths lookup (os.startfile("msedge"))."""
from __future__ import annotations
import os
import shutil
import subprocess
from pathlib import Path

# Linux-named entries in applications.yaml that mean a Windows built-in.
BUILTINS = {"files": "explorer.exe", "file manager": "explorer.exe", "nautilus": "explorer.exe", "explorer": "explorer.exe",
            "terminal": "wt.exe", "console": "wt.exe", "gnome-terminal": "wt.exe"}
# Maintenance shortcuts that must never be launched by a fuzzy match (e.g. "VLC - reset preferences and cache files").
_JUNK = ("uninstall", "reset", "readme", "help", "documentation", "manual", "website", "release notes", "safe mode")

def _builtin(names: list[str]) -> str:
    for n in names:
        exe = BUILTINS.get(n.lower())
        if exe == "wt.exe":  # Windows Terminal is not installed everywhere
            return shutil.which("wt.exe") or shutil.which("powershell.exe") or "powershell.exe"
        if exe:
            return shutil.which(exe) or exe
    return ""

def _start_menu_dirs() -> list[Path]:
    dirs = [os.environ.get("APPDATA", ""), os.environ.get("PROGRAMDATA", "")]
    return [Path(d) / "Microsoft" / "Windows" / "Start Menu" / "Programs" for d in dirs if d]

def find_shortcut(names: list[str], dirs: list[Path] | None = None) -> Path | None:
    """Best Start Menu match across all names: exact, then prefix, then whole-word, so an alias like
    "google-chrome" exactly matching "Google Chrome" beats "chrome" prefixing "Chrome Remote Desktop".
    Hyphens and underscores compare as spaces. Maintenance shortcuts (_JUNK) never match."""
    norm = lambda s: " ".join(s.lower().replace("-", " ").replace("_", " ").split())
    wanted = [norm(n) for n in names if n]
    links = sorted((p for d in (dirs or _start_menu_dirs()) if d.exists() for p in d.rglob("*.lnk")
                    if not any(j in p.stem.lower() for j in _JUNK)), key=lambda p: len(p.stem))  # shortest first
    for rank in (lambda s, n: s == n, lambda s, n: s.startswith(n + " "), lambda s, n: f" {n} " in f" {s} "):
        for name in wanted:
            for link in links:
                if rank(norm(link.stem), name):
                    return link
    return None

def shortcut_target(link: Path) -> str:
    """The .exe a shortcut launches ("" if unknown). Uses pywin32's WScript.Shell, already a Windows dependency."""
    try:
        import win32com.client
        return win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(link)).TargetPath or ""
    except Exception:
        return ""

def _names(name: str, info: dict | None) -> list[str]:
    if not info:
        return [name]
    return [name, info.get("id", ""), info.get("name", ""), *info.get("aliases", [])]

def _target(name: str, info: dict | None) -> tuple[str, str]:
    """(kind, target) where kind is "open" (startfile a shortcut, folder or URL) or "exe"."""
    cmd = (info or {}).get("command", "")
    if cmd.startswith("xdg-open "):  # folders and URLs in applications.yaml
        return "open", os.path.expanduser(cmd[len("xdg-open "):].strip())
    builtin = _builtin(_names(name, info))
    if builtin:
        return "exe", builtin
    link = find_shortcut(_names(name, info))
    if link:
        return "open", str(link)
    for candidate in (cmd.split(" ")[0] if cmd else "", name):
        if candidate and shutil.which(candidate):
            return "exe", shutil.which(candidate)
    return "open", name  # last resort: Windows App Paths (e.g. "msedge", "winword")

def open_app(name: str, info: dict | None) -> tuple[bool, str]:
    kind, target = _target(name, info)
    try:
        if kind == "exe":
            subprocess.Popen([target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.startfile(target)
        return True, f"Opening {name}."
    except OSError:
        return False, f"I couldn't find an app called {name} on this PC."

def _exe_name(name: str, info: dict | None) -> str:
    kind, target = _target(name, info)
    if target.lower().endswith(".lnk"):
        target = shortcut_target(Path(target))
    return Path(target).name if target.lower().endswith(".exe") else ""

def close_app(name: str, info: dict | None) -> tuple[bool, str]:
    """Asks the app to close (taskkill without /F sends WM_CLOSE), so it can save its work."""
    exe = _exe_name(name, info)
    if not exe:
        return False, f"I couldn't tell which program {name} is, so I didn't close anything."
    if exe.lower() == "explorer.exe":  # also the taskbar and desktop shell
        return False, "I won't close File Explorer by name, since that would also take down the taskbar."
    r = subprocess.run(["taskkill", "/IM", exe], capture_output=True, text=True)
    return (True, f"Closed {name}.") if r.returncode == 0 else (False, f"{name} doesn't seem to be running.")

def is_installed(name: str, info: dict | None) -> bool:
    """Found as a built-in, a Start Menu shortcut, on PATH, or a folder/URL entry. The bare App Paths
    fallback in _target() is a guess, so it does not count."""
    kind, target = _target(name, info)
    return kind == "exe" or target.lower().endswith(".lnk") or (info or {}).get("command", "").startswith("xdg-open ")

def is_running(name: str, info: dict | None) -> bool:
    exe = _exe_name(name, info)
    if not exe:
        return False
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"], capture_output=True, text=True).stdout
    return exe.lower() in out.lower()
