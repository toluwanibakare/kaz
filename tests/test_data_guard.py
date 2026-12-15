"""Data guard: plan periods, the phrase parser, the tool and the alerts. Usage is faked; Windows is never queried."""
import asyncio
from datetime import date, datetime

import pytest

from app.desktop import data_usage
from app.desktop.data_usage import app_name, human
from app.memory.data_plans import DataPlans, period
from app.tools.data_guard import DataGuardArgs, check_once, data_guard_tool, parse_data_command

GB = 1024 ** 3
MB = 1024 ** 2


@pytest.fixture
def plans(tmp_path):
    return DataPlans(db_path=tmp_path / "kaz.db")


@pytest.fixture
def usage(monkeypatch):
    """Fake Windows usage: state["total"] bytes for any range, state["apps"] for per-app rows."""
    state = {"network": "Hotspot", "metered": True, "total": 0, "apps": [], "calls": []}

    def fake(start=None, end=None, network=None):
        state["calls"].append((start, end, network))
        out = {"network": state["network"], "metered": state["metered"]}
        if start:
            out.update(total=state["total"], apps=state["apps"])
        return out
    monkeypatch.setattr(data_usage, "IS_WINDOWS", True)
    monkeypatch.setattr(data_usage, "query", fake)
    return state


# ---- plan periods ----
@pytest.mark.parametrize("renew_day, today, expected", [
    (5, date(2026, 12, 6), (date(2026, 12, 5), date(2027, 1, 5))),
    (5, date(2026, 12, 4), (date(2026, 11, 5), date(2026, 12, 5))),
    (31, date(2027, 2, 10), (date(2027, 1, 31), date(2027, 2, 28))),   # short months clamp to their last day
    (31, date(2027, 3, 1), (date(2027, 2, 28), date(2027, 3, 31))),
])
def test_monthly_periods(renew_day, today, expected):
    assert period({"renew_day": renew_day}, today) == expected


def test_bundle_period_and_store(plans):
    plans.set("Hotspot", 10240, start_date=date(2026, 12, 1), days=30)
    plan = plans.get("Hotspot")
    assert period(plan) == (date(2026, 12, 1), date(2026, 12, 31))
    plans.mark_alerted("Hotspot", date(2026, 12, 1), 80)
    assert plans.get("Hotspot")["alerted_pct"] == 80
    plans.set("Hotspot", 5120, renew_day=5)                 # a new plan resets its alerts
    assert plans.get("Hotspot")["alerted_pct"] == 0 and plans.get("Hotspot")["days"] is None
    assert plans.remove("Hotspot") and plans.get("Hotspot") is None and not plans.remove("Hotspot")


# ---- names and sizes ----
def test_app_names_and_sizes():
    assert app_name(r"\device\harddiskvolume3\program files\google\chrome\application\chrome.exe") == "Chrome"
    assert app_name("SpotifyAB.SpotifyMusic_zpdnekdrzrea0") == "Spotify"
    assert app_name("Microsoft.WindowsCalculator_8wekyb3d8bbwe") == "Windows Calculator"
    assert app_name(r"\device\x\tool.exe") == "Tool" and app_name("") == "Windows system"
    assert human(840 * MB) == "840 MB" and human(1.94 * GB) == "1.9 GB"


# ---- phrase parser ----
@pytest.mark.parametrize("said, expected", [
    ("how much data have i used today", {"action": "usage", "period": "today"}),
    ("how much data did i use this week", {"action": "usage", "period": "week"}),
    ("show my data usage this month", {"action": "usage", "period": "month"}),
    ("how much data do i have left", {"action": "left"}),
    ("what's using my data", {"action": "apps", "period": "today"}),
    ("which apps used the most data yesterday", {"action": "apps", "period": "yesterday"}),
    ("set my data plan to 10 gb, renews on the 5th", {"action": "set_plan", "limit_mb": 10240, "renew_day": 5}),
    ("i bought 1.5 gb data for 7 days", {"action": "set_plan", "limit_mb": 1536, "days": 7}),
    ("my data bundle is 500 mb for a week", {"action": "set_plan", "limit_mb": 500, "days": 7}),
    ("set my data plan to 20 gigs", {"action": "set_plan", "limit_mb": 20480}),
    ("remove my data plan", {"action": "remove_plan"}),
    ("is this connection metered", {"action": "metered"}),
])
def test_parses_data_requests(said, expected):
    assert parse_data_command(said) == expected


@pytest.mark.parametrize("said", ["what is data science", "open the database", "how much is 10 gb in mb",
                                  "save this data to a file", "what's on my clipboard"])
def test_leaves_other_requests_alone(said):
    assert parse_data_command(said) is None


# ---- tool ----
def run(args, plans):
    return asyncio.run(data_guard_tool(DataGuardArgs(**args), plans=plans))


def test_usage_and_apps(usage, plans):
    usage.update(total=int(1.9 * GB), apps=[("Spotify", 856 * MB), ("Chrome", 519 * MB), ("Python", 52 * MB), ("Git", MB)])
    assert run({"action": "usage"}, plans) == (True, "You've used 1.9 GB today on Hotspot. Top: Spotify 856 MB, Chrome 519 MB, Python 52 MB.")
    ok, msg = run({"action": "apps", "period": "week"}, plans)
    assert msg == "Top data users in the last 7 days on Hotspot: Spotify 856 MB, Chrome 519 MB, Python 52 MB, Git 1 MB."


def test_plan_set_left_and_remove(usage, plans):
    assert "no data plan set for Hotspot" in run({"action": "left"}, plans)[1]
    usage["total"] = 3 * GB
    ok, msg = run({"action": "set_plan", "limit_mb": 10240, "renew_day": 5}, plans)
    assert ok and msg == "Data plan set for Hotspot: 10.0 GB, renewing on the 5th of each month. Used so far in this period: 3.0 GB."
    start = usage["calls"][-1][0]
    assert start.day == 5 and start.hour == 0 and usage["calls"][-1][2] == "Hotspot"   # counted from the renewal day
    ok, msg = run({"action": "left"}, plans)
    assert msg.startswith("You've used 3.0 GB of 10.0 GB on Hotspot (30%). 7.0 GB left until 5 ")
    usage["total"] = 12 * GB
    assert "(120%). That's 2.0 GB over; the plan renews on 5 " in run({"action": "left"}, plans)[1]
    assert run({"action": "remove_plan"}, plans)[1] == "Removed the data plan for Hotspot."


def test_bundle_defaults_to_30_days_and_ends(usage, plans):
    ok, msg = run({"action": "set_plan", "limit_mb": 2048}, plans)
    assert ok and "2.0 GB for 30 days, until" in msg
    plans.set("Hotspot", 2048, start_date=date(2026, 1, 1), days=30)
    assert run({"action": "left"}, plans)[1] == "Your 2.0 GB plan on Hotspot ended on 31 January. Set a new one when you renew."


def test_not_connected_and_metered(usage, plans):
    assert "Metered connection" not in run({"action": "metered"}, plans)[1]
    usage["metered"] = False
    assert "turn on Metered connection" in run({"action": "metered"}, plans)[1]
    usage["network"] = None
    assert run({"action": "usage"}, plans) == (False, "You're not connected to a network right now.")


# ---- alerts ----
class Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def test_threshold_alerts_fire_once_per_period(usage, plans):
    cfg = Cfg({"data_guard.alert_percents": [80, 100], "data_guard.spike_mb": 500})
    plans.set("Hotspot", 10240, renew_day=datetime.now().day)
    check = lambda: asyncio.run(check_once(plans, {}, cfg))
    usage["total"] = 5 * GB
    assert check() == []
    usage["total"] = int(8.5 * GB)
    alerts = check()
    assert [a[0] for a in alerts] == ["Data Plan"] and "used 85% of your 10.0 GB data plan on Hotspot" in alerts[0][1]
    assert check() == []                                   # already alerted at 80% this period
    usage["total"] = 11 * GB
    assert check()[0][1] == "You've used all of your 10.0 GB data plan on Hotspot."
    assert check() == []


def test_spike_alerts_only_on_metered_or_planned_networks(usage, plans):
    cfg = Cfg({"data_guard.spike_mb": 500})
    usage["apps"] = [("Windows services (incl. updates)", 700 * MB), ("Chrome", 100 * MB)]
    seen = {}
    alerts = asyncio.run(check_once(plans, seen, cfg))
    assert alerts == [("Data Alert", "Windows services (incl. updates) used 700 MB of data in the last hour on Hotspot.", "kaz-data-spike")]
    assert asyncio.run(check_once(plans, seen, cfg)) == []           # not again within 3 hours
    usage["metered"] = False
    assert asyncio.run(check_once(plans, {}, cfg)) == []             # home broadband without a plan: no spike alerts


def test_fast_path_answers_without_the_ai(usage, plans, monkeypatch):
    import app.main as main_mod
    from app.core.permissions import PermissionLevel
    from app.tools.registry import ToolDefinition, ToolRegistry

    async def tool(args):
        return await data_guard_tool(args, plans=plans)
    reg = ToolRegistry()
    reg.register(ToolDefinition("data_usage", "data", DataGuardArgs, tool, PermissionLevel.SAFE))

    class Overlay:
        def update(self, *a, **k): pass

    class TTS:
        spoken = []
        async def speak(self, text, **k): self.spoken.append(text)

    monkeypatch.setattr(main_mod, "_conversation_history", [])
    usage["total"] = 2 * GB
    msg = asyncio.run(main_mod.process_user_command("how much data have I used today", Overlay(), TTS(), reg, None))
    assert msg == "You've used 2.0 GB today on Hotspot." and TTS.spoken == [msg]
