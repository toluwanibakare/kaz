"""System Event & Hardware Monitor for KAZ AI.

Monitors:
- Battery status & capacity (100% full, <15% low warning)
- Connected USB/Phone devices (iPhone, Samsung, Pixel, etc.)
- Network/Wi-Fi connectivity state (online/offline)
- Health posture reminders (every 45 mins active use)
- Idle auto-suspend (system idle > 30 mins)
"""
from __future__ import annotations

import asyncio
import time
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Set

IS_WINDOWS = sys.platform == "win32"

def _battery_windows() -> tuple[int, str]:
    import ctypes

    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    s = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)) or s.BatteryFlag & 128 or s.BatteryLifePercent == 255:
        return 100, "Full"  # no battery (desktop) or unknown: same default as the Linux path
    cap, plugged = s.BatteryLifePercent, s.ACLineStatus == 1
    stat = "Discharging" if not plugged else ("Full" if cap >= 100 else "Charging")
    return cap, stat

def get_battery_info() -> tuple[int, str]:
    """Returns (capacity_percent, status_str e.g. 'Charging', 'Discharging', 'Full')."""
    if IS_WINDOWS:
        return _battery_windows()
    try:
        cap_file = list(Path("/sys/class/power_supply").glob("BAT*/capacity"))
        stat_file = list(Path("/sys/class/power_supply").glob("BAT*/status"))
        cap = int(cap_file[0].read_text().strip()) if cap_file else 100
        stat = stat_file[0].read_text().strip() if stat_file else "Full"
        return cap, stat
    except Exception:
        return 100, "Full"

def get_connected_usb_devices() -> dict[str, str]:
    """Returns dict of {bus_dev_id: device_name} from lsusb."""
    devices = {}
    if not shutil.which("lsusb"):
        return devices
    try:
        out = subprocess.check_output(["lsusb"], text=True, timeout=3)
        for line in out.splitlines():
            # e.g. Bus 003 Device 006: ID 05ac:12a8 Apple, Inc. iPhone 5/5C/5S/6/SE/7/8/X/XR
            match = re.search(r"Bus\s+(\d+)\s+Device\s+(\d+):\s+ID\s+[\da-fA-F:]+\s+(.+)", line)
            if match:
                dev_id = f"{match.group(1)}:{match.group(2)}"
                name = match.group(3).strip()
                name_low = name.lower()
                if "iphone" in name_low or ("apple" in name_low and ("phone" in name_low or "mobile" in name_low or "5/5c" in name_low)):
                    name = "Apple iPhone"
                elif "samsung" in name_low:
                    name = "Samsung"
                elif "pixel" in name_low:
                    name = "Google Pixel"
                else:
                    name = re.sub(r"^Apple,\s*Inc\.\s*", "", name, flags=re.IGNORECASE)
                    name = re.sub(r"^Samsung\s+Electronics\s+Co\.,\s*Ltd\.?\s*", "Samsung ", name, flags=re.IGNORECASE)
                    name = re.sub(r"\s*5/5C/5S/6/SE/7/8/X/XR.*", "", name, flags=re.IGNORECASE).strip()

                # Exclude root hubs and standard PC controllers
                if not any(ignore in name_low for ignore in ("root hub", "synaptics", "camera", "bluetooth", "yichip")):
                    devices[dev_id] = name
    except Exception:
        pass
    return devices

def get_network_state() -> str:
    """Returns 'online' or 'offline'."""
    if IS_WINDOWS:
        # The OS's own connectivity verdict (the taskbar network icon), steadier than one 2s probe.
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()
            nlm = comtypes.client.CreateObject("{DCB00C01-570F-4A9B-8D69-199FDBA5723B}")  # NetworkListManager
            return "online" if nlm.IsConnectedToInternet else "offline"
        except Exception:
            pass  # fall through to the socket probe
    if shutil.which("nmcli"):
        try:
            out = subprocess.check_output(["nmcli", "networking", "connectivity"], text=True, timeout=3).strip().lower()
            if out in ("full", "limited"):
                return "online"
            if out in ("none", "unknown"):
                return "offline"
        except Exception:
            pass
    # Fallback socket ping test
    try:
        import socket
        s = socket.create_connection(("8.8.8.8", 53), timeout=2)
        s.close()
        return "online"
    except Exception:
        return "offline"

def get_idle_seconds() -> int:
    """Returns user idle time in seconds."""
    if IS_WINDOWS:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]

        info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) // 1000
    if shutil.which("xprintidle"):
        try:
            out = subprocess.check_output(["xprintidle"], text=True).strip()
            return int(out) // 1000
        except Exception:
            pass
    try:
        out = subprocess.check_output([
            "gdbus", "call", "--session",
            "--dest", "org.gnome.Mutter.IdleMonitor",
            "--object-path", "/org/gnome/Mutter/IdleMonitor/Core",
            "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime"
        ], text=True, timeout=3)
        m = re.search(r"(\d+)", out)
        if m:
            return int(m.group(1)) // 1000
    except Exception:
        pass
    return 0

class SystemMonitor:
    def __init__(self, posture_mins: int = 45, idle_suspend_mins: int = 0, is_busy=None, is_quiet=None):
        # 0 disables posture reminders / idle auto-suspend. is_busy() -> True while a voice session is active.
        self.is_busy = is_busy
        self.is_quiet = is_quiet  # standby: no unsolicited alerts at all
        self.posture_mins = posture_mins
        self.idle_suspend_mins = idle_suspend_mins
        self._running = False
        self._task: Optional[asyncio.Task] = None

        self._last_battery_stat: Optional[str] = None
        self._battery_warned_low = False
        self._battery_warned_full = False
        self._known_usb: dict[str, str] = {}
        self._last_network: Optional[str] = None
        self._active_mins = 0

    async def start(self, tts=None, overlay=None):
        self._running = True
        self._known_usb = get_connected_usb_devices()
        self._last_network = get_network_state()
        cap, stat = get_battery_info()
        self._last_battery_stat = stat
        self._task = asyncio.create_task(self._loop(tts, overlay))
        print(f"[SystemMonitor] Started. Initial devices: {list(self._known_usb.values())}")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()

    async def _speak_and_notify(self, message: str, title: str, tts, overlay):
        if self.is_quiet and self.is_quiet():
            return
        # Clean long raw kernel USB device model strings
        message = re.sub(r'Apple,\s*Inc\.\s*iPhone(?:\s+5/5C/5S/6/SE/7/8/X/XR)?', 'Apple iPhone', message, flags=re.IGNORECASE)
        message = re.sub(r'iPhone\s+5/5C/5S/6/SE/7/8/X/XR', 'iPhone', message, flags=re.IGNORECASE)
        message = re.sub(r'Samsung\s+Electronics\s+Co\.,\s*Ltd\.?', 'Samsung', message, flags=re.IGNORECASE)

        print(f"KAZ [System Monitor]: {message}")
        # Don't cut into a live conversation: wait (up to 90s) for it to finish.
        waited = 0
        while self.is_busy and self.is_busy() and waited < 90:
            await asyncio.sleep(2)
            waited += 2
        from app.remote.push import notify_nowait
        notify_nowait(title, message, tag="kaz-" + title.lower().replace(" ", "-"))   # mirror to the phone if it subscribed
        if overlay:
            overlay.update(title, message)
        if tts:
            from app.audio.sounds import play_sound
            await play_sound("alert")
            await tts.speak(message)

    _last_battery_stat_first = True

    async def _loop(self, tts, overlay):
        while self._running:
            await asyncio.sleep(15)  # Poll state every 15 seconds

            # 1. Battery & Power Monitor
            cap, stat = get_battery_info()

            # Charger Plugged / Unplugged State Change
            if self._last_battery_stat and stat != self._last_battery_stat:
                if stat == "Charging":
                    await self._speak_and_notify(
                        f"Boss, your laptop charger has been plugged in. Battery at {cap}%.",
                        "Charger Plugged In", tts, overlay
                    )
                elif stat == "Discharging":
                    await self._speak_and_notify(
                        f"Boss, your laptop charger was unplugged. Battery running on battery at {cap}%.",
                        "Charger Unplugged", tts, overlay
                    )
            self._last_battery_stat = stat

            if self._last_battery_stat_first:
                # Already full when KAZ (re)started: that alert was already given earlier, don't repeat it.
                self._last_battery_stat_first = False
                if cap >= 99 and stat != "Discharging":
                    self._battery_warned_full = True

            if stat in ("Charging", "Full", "Not charging") and cap >= 99 and not self._battery_warned_full:
                self._battery_warned_full = True
                await self._speak_and_notify(
                    "Boss, your laptop battery is fully charged at 100%. You can unplug the charger.",
                    "Battery Full", tts, overlay
                )
            elif stat == "Discharging" and cap <= 15 and not self._battery_warned_low:
                self._battery_warned_low = True
                await self._speak_and_notify(
                    f"Boss, warning! Your laptop battery is low at {cap}%. Please plug in the charger.",
                    "Battery Low", tts, overlay
                )
            elif cap > 20:
                self._battery_warned_low = False
            if stat == "Discharging" and cap <= 90:
                self._battery_warned_full = False  # it really drained: the next time it fills up, say so once more

            # 2. USB / Phone Connection Monitor
            current_usb = get_connected_usb_devices()
            # New device plugged in
            for dev_id, dev_name in current_usb.items():
                if dev_id not in self._known_usb:
                    await self._speak_and_notify(
                        f"Boss, your {dev_name} has been connected to your laptop.",
                        "Device Connected", tts, overlay
                    )
            # Device unplugged
            for dev_id, dev_name in list(self._known_usb.items()):
                if dev_id not in current_usb:
                    await self._speak_and_notify(
                        f"Boss, {dev_name} was disconnected.",
                        "Device Disconnected", tts, overlay
                    )
            self._known_usb = current_usb

            # 3. Network Connection Monitor
            net_state = get_network_state()
            if self._last_network and net_state != self._last_network:
                if net_state == "offline":
                    await self._speak_and_notify(
                        "Boss, your Wi-Fi connection was lost. You are currently offline.",
                        "Network Disconnected", tts, overlay
                    )
                else:
                    await self._speak_and_notify(
                        "Boss, internet connection has been restored.",
                        "Network Reconnected", tts, overlay
                    )
            self._last_network = net_state

            # 4. Posture & Idle Monitor (checked every 60s)
            idle_sec = get_idle_seconds()
            if self.idle_suspend_mins and idle_sec >= self.idle_suspend_mins * 60:
                print(f"[SystemMonitor] Idle threshold ({self.idle_suspend_mins}m) reached. Suspending system...")
                if shutil.which("systemctl"):
                    subprocess.run(["systemctl", "suspend"], check=False)
                await asyncio.sleep(120)

            if idle_sec < 120:
                self._active_mins += 0.25  # 15s increment
                if self.posture_mins and self._active_mins >= self.posture_mins:
                    self._active_mins = 0
                    await self._speak_and_notify(
                        "Boss, you have been working for 45 minutes. Take a quick minute to stand up and stretch.",
                        "Posture Reminder", tts, overlay
                    )
            else:
                self._active_mins = 0
