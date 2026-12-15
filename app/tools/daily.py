"""Everyday tools: system status, currency conversion (Naira-first), email drafts, morning briefing, lock, theme."""
from __future__ import annotations
import datetime
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote
import httpx
from pydantic import BaseModel, Field

# ---------------------------------------------------------------- system status
class SystemStatusArgs(BaseModel):
    what: str = Field(default="all", description="battery, memory, disk, wifi, or all")

IS_WINDOWS = sys.platform == "win32"

def _meminfo_windows() -> tuple[float, float]:
    import ctypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    m = MEMORYSTATUSEX(dwLength=ctypes.sizeof(MEMORYSTATUSEX))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullTotalPhys / 2**30, m.ullAvailPhys / 2**30

def _meminfo() -> tuple[float, float]:
    if IS_WINDOWS:
        return _meminfo_windows()
    vals = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, _, v = line.partition(":")
        vals[k] = int(v.strip().split()[0])  # kB
    total, avail = vals["MemTotal"] / 1048576, vals["MemAvailable"] / 1048576
    return total, avail

def parse_netsh_ssid(out: str) -> str | None:
    """SSID of the connected interface from `netsh wlan show interfaces` (skips the BSSID line)."""
    import re
    m = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", out, re.MULTILINE)
    return m.group(1) if m else None

def _wifi_name() -> str | None:
    if IS_WINDOWS:
        try:
            return parse_netsh_ssid(subprocess.check_output(["netsh", "wlan", "show", "interfaces"], text=True, timeout=4))
        except Exception:
            return None
    if not shutil.which("nmcli"):
        return None
    try:
        out = subprocess.check_output(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], text=True, timeout=4)
        for line in out.splitlines():
            if line.startswith("yes:"):
                return line.split(":", 1)[1] or None
    except Exception:
        pass
    return None

def _uptime() -> str:
    if IS_WINDOWS:
        import ctypes
        ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        secs = ctypes.windll.kernel32.GetTickCount64() // 1000
    else:
        secs = int(float(Path("/proc/uptime").read_text().split()[0]))
    h, m = divmod(secs // 60, 60)
    return f"{h} hours {m} minutes" if h else f"{m} minutes"

async def system_status(args: SystemStatusArgs):
    from app.desktop.system_monitor import get_battery_info
    what = args.what.lower()
    parts = []
    if what in ("all", "battery", "power", "charge"):
        cap, stat = get_battery_info()
        parts.append(f"Battery is at {cap} percent and {stat.lower()}.")
    if what in ("all", "memory", "ram"):
        total, avail = _meminfo()
        parts.append(f"You have {avail:.1f} of {total:.0f} gigabytes of memory free.")
    if what in ("all", "disk", "storage", "space"):
        du = shutil.disk_usage(str(Path.home()))
        parts.append(f"Storage: {du.free / 1e9:.0f} gigabytes free of {du.total / 1e9:.0f}.")
    if what in ("all", "wifi", "network", "internet"):
        ssid = _wifi_name()
        parts.append(f"You're connected to {ssid}." if ssid else "I don't see an active Wi-Fi connection.")
    if what == "all":
        parts.append(f"The laptop has been on for {_uptime()}.")
    return True, " ".join(parts) or "I'm not sure what status you want."

# ---------------------------------------------------------------- currency
class ConvertCurrencyArgs(BaseModel):
    amount: float = Field(default=1.0, description="Amount to convert")
    from_currency: str = Field(description="Currency code or name, e.g. USD, dollars, pounds")
    to_currency: str = Field(default="NGN", description="Currency code or name; defaults to Nigerian naira")

CURRENCY_NAMES = {
    "naira": "NGN", "ngn": "NGN", "₦": "NGN", "dollar": "USD", "dollars": "USD", "usd": "USD", "$": "USD", "bucks": "USD",
    "pound": "GBP", "pounds": "GBP", "sterling": "GBP", "gbp": "GBP", "£": "GBP", "euro": "EUR", "euros": "EUR", "eur": "EUR", "€": "EUR",
    "cedi": "GHS", "cedis": "GHS", "ghs": "GHS", "rand": "ZAR", "zar": "ZAR", "yen": "JPY", "jpy": "JPY",
    "yuan": "CNY", "rmb": "CNY", "cny": "CNY", "rupee": "INR", "rupees": "INR", "inr": "INR", "cad": "CAD", "aud": "AUD",
    "shilling": "KES", "shillings": "KES", "kes": "KES", "dirham": "AED", "dirhams": "AED", "aed": "AED", "cfa": "XOF", "franc": "CHF", "chf": "CHF",
}

def currency_code(text: str) -> str:
    t = text.strip().lower().rstrip(".")
    if t in CURRENCY_NAMES:
        return CURRENCY_NAMES[t]
    t = t.removeprefix("nigerian ").removeprefix("us ").removeprefix("american ").removeprefix("british ")
    return CURRENCY_NAMES.get(t, text.strip().upper())

def fmt_money(amount: float, code: str) -> str:
    symbol = {"NGN": "₦", "USD": "$", "GBP": "£", "EUR": "€"}.get(code)
    body = f"{amount:,.2f}"
    return f"{symbol}{body}" if symbol else f"{body} {code}"

async def convert_currency(args: ConvertCurrencyArgs):
    src, dst = currency_code(args.from_currency), currency_code(args.to_currency)
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            r = await client.get(f"https://open.er-api.com/v6/latest/{src}")
        data = r.json()
        rate = data["rates"].get(dst)
        if data.get("result") != "success" or rate is None:
            return False, f"I couldn't find an exchange rate from {src} to {dst}."
    except Exception as e:
        return False, f"I couldn't reach the exchange rate service: {type(e).__name__}."
    total = args.amount * rate
    # Tiny rates (e.g. 1 NGN in GBP) read better inverted: "1 GBP is ₦1,760".
    rate_text = f"1 {src} is {fmt_money(rate, dst)}" if rate >= 0.01 else f"1 {dst} is {fmt_money(1 / rate, src)}"
    return True, f"{fmt_money(args.amount, src)} is about {fmt_money(total, dst)}. The rate: {rate_text}."

# ---------------------------------------------------------------- email draft
class DraftEmailArgs(BaseModel):
    to: str = Field(default="", description="Recipient email address (optional)")
    subject: str = Field(default="", description="Subject line")
    body: str = Field(description="The full email text, written for TMB")

def gmail_compose_url(to: str, subject: str, body: str) -> str:
    return ("https://mail.google.com/mail/?view=cm&fs=1"
            f"&to={quote(to)}&su={quote(subject)}&body={quote(body)}")

async def draft_email(args: DraftEmailArgs):
    from app.tools.browser import browser
    ok, msg = await browser.open(gmail_compose_url(args.to, args.subject, args.body))
    if not ok:
        return False, f"I couldn't open the draft: {msg}"
    return True, "I've opened the draft in Gmail. Read it over and press send when you're happy."

# ---------------------------------------------------------------- morning briefing
class BriefingArgs(BaseModel):
    pass

def _greeting() -> str:
    h = datetime.datetime.now().hour
    return "Good morning" if h < 12 else ("Good afternoon" if h < 18 else "Good evening")

async def daily_briefing(_args: BriefingArgs):
    from app.desktop.system_monitor import get_battery_info
    now = datetime.datetime.now()
    parts = [f"{_greeting()}, Boss. It's {now.strftime('%A, %B')} {now.day}, {now.hour % 12 or 12}:{now.strftime('%M %p')}."]

    try:
        from app.tools.weather import get_weather_tool, WeatherArgs
        ok, w = await get_weather_tool(WeatherArgs(location="auto"))
        if ok:
            cond = next((l.split(":", 1)[1].strip() for l in w.splitlines() if "Condition" in l), "")
            temp = next((l.split(":", 1)[1].strip().split(" ")[0] for l in w.splitlines() if "Temperature" in l), "")
            city = w.splitlines()[0].replace("Weather for ", "").rstrip(":").split(",")[0]
            parts.append(f"In {city} it's {temp} and {cond.lower()}.")
    except Exception:
        pass

    try:
        from app.memory.calendar import CalendarStore
        events = CalendarStore().get_today_events()
        if events:
            parts.append("On your calendar today: " + "; ".join(f"{e['title']} at {e['start_time']}" for e in events[:4]) + ".")
        else:
            parts.append("Your calendar is clear today.")
    except Exception:
        pass

    try:
        from app.memory.tasks import TaskStore
        pending = [t for t in TaskStore().list() if not t["completed"]]
        if pending:
            titles = ", ".join(t["title"] for t in pending[:3])
            parts.append(f"You have {len(pending)} open task{'s' if len(pending) != 1 else ''}: {titles}.")
    except Exception:
        pass

    try:
        from app.watcher import get_overdue, get_upcoming_deadlines
        today = datetime.date.today()
        overdue = get_overdue(today)
        soon = get_upcoming_deadlines(7, today)
        if overdue:
            parts.append("Overdue: " + "; ".join(i.label(today) for i in overdue) + ".")
        if soon:
            parts.append("Coming up in the next 7 days: " + "; ".join(i.label(today) for i in soon) + ".")
    except Exception:
        pass

    try:
        import asyncio
        from app.inbox.triage import morning_triage
        summary = await asyncio.to_thread(morning_triage)
        if summary.ranked:
            needs = [r for r in summary.ranked if r.needs_reply]
            if needs:
                top = needs[0]
                parts.append(f"Inbox: {len(needs)} message{'s' if len(needs) != 1 else ''} need{'s' if len(needs) == 1 else ''} a reply. "
                             f"Top one: {top.message.subject} from {top.message.sender}.")
                if summary.drafts:
                    parts.append(f"{len(summary.drafts)} reply draft{'s' if len(summary.drafts) != 1 else ''} saved for your approval. Nothing was sent.")
    except Exception:
        pass

    try:
        from app.tools.timer_alarm import _active_timers
        if _active_timers:
            parts.append(f"{len(_active_timers)} timer or alarm is running.")
    except Exception:
        pass

    cap, stat = get_battery_info()
    if stat.lower() == "discharging" and cap < 40:
        parts.append(f"Your battery is at {cap} percent, so plug in soon.")
    return True, " ".join(parts)

async def _push_daily_briefing():
    from app.remote.push import notify
    ok, text = await daily_briefing(BriefingArgs())
    if ok and text:
        await notify("Morning briefing", text, tag="kaz-briefing")

def _next_run(hhmm: str) -> datetime.datetime:
    now = datetime.datetime.now()
    try:
        hour, minute = (int(x) for x in hhmm.split(":"))
    except Exception:
        hour, minute = 7, 30
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += datetime.timedelta(days=1)
    return target

async def schedule_daily_briefing_push():
    """Pushes the morning briefing to the phone once a day at config `briefing.time`, independent of standby —
    the whole point of push is reaching TMB when the island/voice isn't up. Never fires twice for the same day."""
    import asyncio
    import time as _time
    from app.core.config import get_config
    while True:
        cfg = get_config()
        if not cfg.get("briefing.push", True):
            await asyncio.sleep(1800)
            continue
        target = _next_run(cfg.get("briefing.time", "07:30"))
        remaining = (target - datetime.datetime.now()).total_seconds()
        while remaining > 0:
            await asyncio.sleep(min(remaining, 60))   # wall-clock aware: re-checks real time, survives suspend
            remaining = (target - datetime.datetime.now()).total_seconds()
        try:
            await _push_daily_briefing()
        except Exception:
            import logging
            logging.getLogger("kaz-ai.daily").exception("Morning briefing push failed")


async def schedule_watcher_alerts():
    """Daily watcher check at config `watcher.time` (or `briefing.time` when unset): HUD alerts for overdue
    and upcoming deadlines. Same once-a-day pattern as the briefing push. Skipped when `watcher.enabled`
    is false, and silent when nothing is due."""
    import asyncio
    from app.core.config import get_config
    while True:
        cfg = get_config()
        if not cfg.get("watcher.enabled", True):
            await asyncio.sleep(1800)
            continue
        target = _next_run(cfg.get("watcher.time", cfg.get("briefing.time", "07:30")))
        remaining = (target - datetime.datetime.now()).total_seconds()
        while remaining > 0:
            await asyncio.sleep(min(remaining, 60))
            remaining = (target - datetime.datetime.now()).total_seconds()
        try:
            from app.watcher import Watcher
            await asyncio.to_thread(Watcher.from_config().check_and_alert)
        except Exception:
            import logging
            logging.getLogger("kaz-ai.daily").exception("Watcher daily alert failed")

# ---------------------------------------------------------------- lock + theme
class EmptyArgs(BaseModel):
    pass

async def lock_screen(_args: EmptyArgs):
    if IS_WINDOWS:
        from app.platform import get_platform_adapter
        ok, msg = await get_platform_adapter().lock_screen()
        return (True, "Locking your screen.") if ok else (False, msg)
    try:
        subprocess.Popen(["loginctl", "lock-session"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, "Locking your screen."
    except Exception as e:
        return False, f"I couldn't lock the screen: {e}"

class DarkModeArgs(BaseModel):
    mode: str = Field(default="toggle", description="dark, light, or toggle")

def _color_scheme() -> str:
    out = subprocess.check_output(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"], text=True).strip().strip("'")
    return out

_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

def _set_dark_mode_windows(mode: str) -> tuple[bool, str]:
    """Windows keeps the theme in two HKCU registry values (1 = light); broadcasting ImmersiveColorSet
    makes open apps and the taskbar switch at once."""
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        current_dark = winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
        want_dark = (not current_dark) if mode == "toggle" else mode.startswith("dark")
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 0 if want_dark else 1)
    HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x001A, 0x0002
    ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "ImmersiveColorSet",
                                             SMTO_ABORTIFHUNG, 1000, None)
    return True, "Switched to dark mode." if want_dark else "Switched to light mode."

async def set_dark_mode(args: DarkModeArgs):
    mode = args.mode.lower()
    if IS_WINDOWS:
        try:
            return _set_dark_mode_windows(mode)
        except OSError as e:
            return False, f"I couldn't change the theme: {e}"
    try:
        current_dark = _color_scheme() == "prefer-dark"
        want_dark = (not current_dark) if mode == "toggle" else mode.startswith("dark")
        subprocess.run(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme",
                        "prefer-dark" if want_dark else "default"], check=True, timeout=4)
        return True, "Switched to dark mode." if want_dark else "Switched to light mode."
    except Exception as e:
        return False, f"I couldn't change the theme: {e}"
