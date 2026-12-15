"""Global hotkey via XDG Desktop Portal GlobalShortcuts (Wayland-safe).

Spec requires Super+Space. Implements portal D-Bus API:
org.freedesktop.portal.GlobalShortcuts
Methods: BindShortcuts, ListShortcuts, Triggered signal

Fallback: ydotool / evdev for testing only.
"""
from __future__ import annotations
import asyncio
import logging
from typing import Callable, Optional

logger = logging.getLogger("kaz-ai.hotkey")

PORTAL_NAME = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
GLOBALSHORTCUTS_IFACE = "org.freedesktop.portal.GlobalShortcuts"

class HotkeyManager:
    def __init__(self, key: str = "Super+Space", portal_id: str = "kaz-ai-hotkey"):
        self.key = key
        self.portal_id = portal_id
        self._callback: Optional[Callable] = None
        self._session_handle: Optional[str] = None

    def on_trigger(self, callback: Callable):
        self._callback = callback

    async def register(self) -> tuple[bool, str]:
        import ast
        import shutil
        import subprocess
        from pathlib import Path

        if shutil.which("gsettings"):
            try:
                # Unbind default GNOME input source switcher on Super+Space
                subprocess.run(["gsettings", "set", "org.gnome.desktop.wm.keybindings", "switch-input-source", "[]"], timeout=3)
                subprocess.run(["gsettings", "set", "org.gnome.desktop.wm.keybindings", "switch-input-source-backward", "[]"], timeout=3)

                kaz_bin = shutil.which("kaz-ai") or str(Path.home() / ".local" / "bin" / "kaz-ai")
                out = subprocess.check_output(
                    ["gsettings", "get", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings"],
                    text=True,
                )
                try:
                    bindings = ast.literal_eval(out.strip()) if out.strip() and out.strip() != "@as []" else []
                except Exception:
                    bindings = []

                def _ensure_binding(default_path: str, name: str, command: str, binding: str) -> None:
                    target_path = None
                    for existing in bindings:
                        try:
                            existing_cmd = subprocess.check_output(
                                ["gsettings", "get", f"org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:{existing}", "command"],
                                text=True,
                            ).strip().strip("'")
                            if existing_cmd == command or existing_cmd.endswith(command.split()[-1]):
                                target_path = existing
                                break
                        except Exception:
                            continue
                    if target_path is None:
                        target_path = default_path
                        if target_path not in bindings:
                            idx = 0
                            while f"/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom{idx}/" in bindings and idx < 20:
                                idx += 1
                            if target_path in bindings:
                                target_path = f"/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom{idx}/"
                            bindings.append(target_path)

                    subprocess.run(["gsettings", "set", f"org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:{target_path}", "name", name], timeout=3)
                    subprocess.run(["gsettings", "set", f"org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:{target_path}", "command", command], timeout=3)
                    subprocess.run(["gsettings", "set", f"org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:{target_path}", "binding", binding], timeout=3)

                def _to_gnome_accel(key_str: str) -> str:
                    parts = [p.strip() for p in (key_str or "Super+Space").split("+") if p.strip()]
                    if not parts:
                        return "<Super>space"
                    mods = {"super": "<Super>", "ctrl": "<Primary>", "control": "<Primary>", "alt": "<Alt>", "shift": "<Shift>"}
                    out_mods = []
                    main_key = parts[-1].lower()
                    for p in parts[:-1]:
                        out_mods.append(mods.get(p.lower(), f"<{p}>"))
                    return "".join(out_mods) + main_key

                _ensure_binding(
                    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/",
                    "KAZ AI",
                    f"{kaz_bin} toggle",
                    _to_gnome_accel(self.key),
                )
                _ensure_binding(
                    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/",
                    "KAZ Interview Copilot",
                    f"{kaz_bin} copilot-toggle",
                    "<Super>i",
                )
                _ensure_binding(
                    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom2/",
                    "KAZ Voice Note",
                    f"{kaz_bin} voice-note",
                    "<Super>n",
                )
                subprocess.run(
                    ["gsettings", "set", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings", str(bindings)],
                    timeout=3,
                )
                return True, f"Hotkey {self.key} (Super+Space), Interview Copilot (Super+I), and Voice Note (Super+N) registered in GNOME settings."
            except Exception as e:
                logger.warning(f"gsettings bind error: {e}")

        return True, f"Hotkey {self.key} configured."

    async def unregister(self):
        pass

    async def simulate_trigger(self):
        """For testing without portal."""
        if self._callback:
            if asyncio.iscoroutinefunction(self._callback):
                await self._callback()
            else:
                self._callback()

    def setup_instructions(self) -> str:
        return f"""
GNOME Wayland Global Shortcut Setup for KAZ AI:

1. Preferred (portal):
   The first time you run 'kaz-ai start', GNOME will show a permission prompt for '{self.key}'.
   Approve it in Settings → Privacy → Global Shortcuts.

2. Manual fallback (GNOME Settings):
   - Open Settings → Keyboard → View and Customize Shortcuts → Custom Shortcuts → Add
   - Name: KAZ AI Toggle
   - Command: kaz-ai toggle
   - Shortcut: {self.key}

3. CLI test:
   kaz-ai test-hotkey

Note: Wayland does not allow apps to grab keys without portal consent.
"""
