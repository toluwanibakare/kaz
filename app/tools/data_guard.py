"""Data guard: how much internet data the PC uses, a data plan per network, and alerts before the plan runs out.

Usage comes from app/desktop/data_usage.py (Windows' own records), plans from app/memory/data_plans.py.
"""
from __future__ import annotations
import asyncio
import re
import time
from datetime import date, datetime, timedelta
from typing import Literal, Optional
from pydantic import BaseModel

from app.core.logging import get_logger
from app.desktop import data_usage
from app.desktop.data_usage import human
from app.memory.data_plans import DataPlans, period, start_of

log = get_logger("kaz-ai.data_guard")
MB = 1024 ** 2

class DataGuardArgs(BaseModel):
    action: Literal["usage", "left", "apps", "set_plan", "remove_plan", "metered"] = "usage"
    period: Literal["today", "yesterday", "week", "month"] = "today"
    limit_mb: float = 0          # set_plan: the plan's size
    renew_day: int = 0           # set_plan: renews monthly on this day, or
    days: int = 0                # set_plan: a bundle lasting this many days from today (default 30)

_PERIOD_WORDS = {"today": "today", "yesterday": "yesterday", "week": "in the last 7 days", "month": "this month"}

def _range(p: str, now: datetime) -> tuple[datetime, datetime]:
    midnight = start_of(now.date())
    return {"today": (midnight, now), "yesterday": (midnight - timedelta(days=1), midnight),
            "week": (now - timedelta(days=7), now), "month": (start_of(now.date().replace(day=1)), now)}[p]

def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"

def _when(d: date) -> str:
    return f"{d.day} {d.strftime('%B')}"

def _top(apps: list, n: int = 3) -> str:
    return ", ".join(f"{name} {human(b)}" for name, b in apps[:n])

def plan_status(plan: dict, used: int, today: Optional[date] = None) -> dict:
    today = today or date.today()
    start, end = period(plan, today)
    limit = plan["limit_mb"] * MB
    return {"start": start, "end": end, "ended": today >= end, "used": used, "limit": limit,
            "left": max(limit - used, 0), "pct": int(used * 100 / limit) if limit else 0}

def _plan_line(plan: dict) -> str:
    size = human(plan["limit_mb"] * MB)
    if plan.get("renew_day"):
        return f"{size}, renewing on the {_ordinal(plan['renew_day'])} of each month"
    start, end = period(plan)
    return f"{size} for {plan['days']} days, until {_when(end)}"

async def _query(*a, **k) -> dict:
    return await asyncio.to_thread(data_usage.query, *a, **k)

async def data_guard_tool(args: DataGuardArgs, plans: Optional[DataPlans] = None):
    if not data_usage.IS_WINDOWS:
        return False, "Data usage tracking works on Windows only for now."
    plans = plans or DataPlans()
    now = datetime.now()
    try:
        if args.action in ("usage", "apps"):
            info = await _query(*_range(args.period, now))
        else:
            info = await _query()
    except Exception as e:
        log.warning("data usage: %s", e)
        return False, "I couldn't read the data usage from Windows."
    net = info.get("network")
    if not net:
        return False, "You're not connected to a network right now."

    if args.action == "usage":
        msg = f"You've used {human(info['total'])} {_PERIOD_WORDS[args.period]} on {net}."
        return True, msg + (f" Top: {_top(info['apps'])}." if info.get("apps") else "")
    if args.action == "apps":
        if not info.get("apps"):
            return True, f"No app has used data on {net} {_PERIOD_WORDS[args.period]}."
        return True, f"Top data users {_PERIOD_WORDS[args.period]} on {net}: {_top(info['apps'], 5)}."
    if args.action == "metered":
        if info["metered"]:
            return True, f"{net} is set as metered, so Windows holds back updates and OneDrive syncs on it."
        return True, (f"{net} is not metered, so Windows can download updates freely on it. To change that: "
                      f"Settings, Network and Internet, open {net}, and turn on Metered connection.")
    if args.action == "remove_plan":
        ok = await asyncio.to_thread(plans.remove, net)
        return True, f"Removed the data plan for {net}." if ok else f"There's no data plan set for {net}."
    if args.action == "set_plan":
        if args.limit_mb <= 0:
            return False, "How big is the plan? For example: set my data plan to 10 GB, renews on the 5th."
        if args.renew_day and not 1 <= args.renew_day <= 31:
            return False, "The renewal day has to be between 1 and 31."
        if args.renew_day:
            await asyncio.to_thread(plans.set, net, args.limit_mb, renew_day=args.renew_day)
        else:
            await asyncio.to_thread(plans.set, net, args.limit_mb, start_date=now.date(), days=args.days or 30)
    plan = await asyncio.to_thread(plans.get, net)
    if not plan:
        return True, (f"There's no data plan set for {net}. Tell me its size, for example: "
                      f"set my data plan to 10 GB, renews on the 5th.")
    start, _ = period(plan, now.date())
    try:
        used = (await _query(start_of(start), now, network=net))["total"]
    except Exception as e:
        log.warning("data usage: %s", e)
        return False, "I couldn't read the data usage from Windows."
    s = plan_status(plan, used, now.date())
    if args.action == "set_plan":
        return True, f"Data plan set for {net}: {_plan_line(plan)}. Used so far in this period: {human(used)}."
    if s["ended"]:
        return True, f"Your {human(s['limit'])} plan on {net} ended on {_when(s['end'])}. Set a new one when you renew."
    head = f"You've used {human(used)} of {human(s['limit'])} on {net} ({s['pct']}%)."
    if used > s["limit"]:
        return True, f"{head} That's {human(used - s['limit'])} over; the plan renews on {_when(s['end'])}."
    return True, f"{head} {human(s['left'])} left until {_when(s['end'])}."


# ---- phrases ----
_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(tb|gb|gigs?|gigabytes?|g|mb|megs?|megabytes?)\b")

def _period_of(low: str) -> str:
    for word, p in (("yesterday", "yesterday"), ("week", "week"), ("month", "month")):
        if re.search(rf"\b{word}\b", low):
            return p
    return "today"

def parse_data_command(low: str) -> Optional[dict]:
    """DataGuardArgs fields for a data-usage request, None for anything else."""
    if re.search(r"\bmetered\b", low):
        return {"action": "metered"}
    if not re.search(r"\bdata\b", low):
        return None
    if re.search(r"\b(remove|delete|clear|cancel)\b.*\bdata (?:plan|bundle|limit|cap)\b", low):
        return {"action": "remove_plan"}
    amount = _AMOUNT.search(low)
    if amount and re.search(r"\b(set|my|new|bought|subscribed|add)\b.*\b(plan|bundle|limit|cap)\b|\bfor (\d+|a) (days?|week|month)\b", low):
        n, unit = float(amount.group(1)), amount.group(2)
        args = {"action": "set_plan", "limit_mb": n * (1024 ** 2 if unit == "tb" else 1024 if unit.startswith("g") else 1)}
        day = re.search(r"\b(?:renews?|renewing|resets?|restarts?|starts?)\b\D{0,12}?(\d{1,2})(?:st|nd|rd|th)?\b", low)
        days = re.search(r"\bfor (\d+|a) (days?|weeks?|months?)\b", low)
        if day:
            args["renew_day"] = int(day.group(1))
        elif days:
            count = 1 if days.group(1) == "a" else int(days.group(1))
            args["days"] = count * {"d": 1, "w": 7, "m": 30}[days.group(2)[0]]
        return args
    if re.search(r"\b(left|remaining|remain|balance)\b", low):
        return {"action": "left"}
    if re.search(r"\b(what|which)\b.*\b(using|eating|consuming|uses|used|burn\w*|taking|most)\b", low) and "how much" not in low:
        return {"action": "apps", "period": _period_of(low)}
    if re.search(r"\bhow much data\b|\bdata usage\b|\bdata (?:have|did) i use", low):
        return {"action": "usage", "period": _period_of(low)}
    return None


# ---- background alerts ----
async def watch_data_usage(tts=None, overlay=None, is_quiet=None, plans: Optional[DataPlans] = None) -> None:
    """Every check_minutes: alert once per plan period at each alert_percents threshold, and when one app uses
    spike_mb or more within an hour on a metered or planned network (each app at most every 3 hours)."""
    from app.core.config import get_config
    from app.tools.proactive import _deliver_proactive
    if not data_usage.IS_WINDOWS:
        return
    cfg = get_config()
    plans = plans or DataPlans()
    interval = float(cfg.get("data_guard.check_minutes", 10)) * 60
    spikes_seen: dict[str, float] = {}
    while True:
        await asyncio.sleep(interval)
        try:
            for title, msg, tag in await check_once(plans, spikes_seen, cfg):
                await _deliver_proactive(title, msg, tag, tts=tts, overlay=overlay, is_quiet=is_quiet)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("data guard: %s", e)

async def check_once(plans: DataPlans, spikes_seen: dict, cfg) -> list[tuple[str, str, str]]:
    now = datetime.now()
    hour = await _query(now - timedelta(hours=1), now)
    net = hour.get("network")
    if not net:
        return []
    alerts = []
    plan = await asyncio.to_thread(plans.get, net)
    if plan:
        start, end = period(plan, now.date())
        if now.date() < end:
            s = plan_status(plan, (await _query(start_of(start), now, network=net))["total"], now.date())
            done = plan["alerted_pct"] if plan.get("alerted_period") == start.isoformat() else 0
            crossed = [p for p in sorted(int(x) for x in cfg.get("data_guard.alert_percents", [80, 100])) if s["pct"] >= p > done]
            if crossed:
                pct = crossed[-1]
                await asyncio.to_thread(plans.mark_alerted, net, start, pct)
                msg = (f"You've used all of your {human(s['limit'])} data plan on {net}." if pct >= 100 else
                       f"You've used {s['pct']}% of your {human(s['limit'])} data plan on {net}. "
                       f"{human(s['left'])} left until {_when(s['end'])}.")
                alerts.append(("Data Plan", msg, "kaz-data-plan"))
    if plan or hour.get("metered"):
        limit = float(cfg.get("data_guard.spike_mb", 500)) * MB
        for name, b in hour.get("apps") or []:
            if b >= limit and time.monotonic() - spikes_seen.get(name, -1e9) > 3 * 3600:
                spikes_seen[name] = time.monotonic()
                alerts.append(("Data Alert", f"{name} used {human(b)} of data in the last hour on {net}.", "kaz-data-spike"))
    return alerts
