import pytest
from urllib.parse import urlparse, parse_qs
from app.tools import daily

def test_currency_names_and_codes():
    assert daily.currency_code("naira") == "NGN"
    assert daily.currency_code("Dollars") == "USD"
    assert daily.currency_code("pounds") == "GBP"
    assert daily.currency_code("Nigerian naira") == "NGN"
    assert daily.currency_code("jpy") == "JPY"

def test_naira_formatting_uses_symbol():
    assert daily.fmt_money(1500000, "NGN") == "₦1,500,000.00"
    assert daily.fmt_money(10, "CAD") == "10.00 CAD"

def test_gmail_url_encodes_everything():
    url = daily.gmail_compose_url("ade@example.com", "Running late & sorry", "Hi Ade,\nI'll be 10 min late.")
    q = parse_qs(urlparse(url).query)
    assert q["to"] == ["ade@example.com"] and q["su"] == ["Running late & sorry"]
    assert q["body"] == ["Hi Ade,\nI'll be 10 min late."]
    assert "&sorry" not in url  # the ampersand in the subject must be escaped

@pytest.mark.asyncio
async def test_system_status_reads_this_machine():
    ok, msg = await daily.system_status(daily.SystemStatusArgs(what="all"))
    assert ok and "Battery" in msg and "memory" in msg and "Storage" in msg


def test_briefing_time_has_no_platform_specific_format(monkeypatch):
    """`%-I` only works on Linux strftime; on Windows it raised 'Invalid format string' and the briefing failed."""
    import datetime
    import sys

    class FixedDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 7, 14, 5)

    monkeypatch.setattr(daily.datetime, "datetime", FixedDateTime)
    for mod in ("app.tools.weather", "app.memory.calendar", "app.memory.tasks", "app.watcher",
                "app.inbox.triage", "app.tools.timer_alarm"):
        monkeypatch.setitem(sys.modules, mod, None)   # every optional section is skipped: no network, no real data
    import asyncio
    ok, text = asyncio.run(daily.daily_briefing(daily.BriefingArgs()))
    assert ok
    assert "It's Monday, December 7, 2:05 PM." in text
