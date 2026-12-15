import os

os.environ["KAZ_NO_MIGRATE"] = "1"   # never move the real data folder (app/core/config.py) during tests
os.environ["KAZ_NO_CREDENTIALS"] = "1"   # never read the real Credential Manager (app/setup/credentials.py)

import pytest

@pytest.fixture(autouse=True)
def _isolate_timers_db(tmp_path, monkeypatch):
    """Timers persist to SQLite now; tests must never write to the real ~/.local/share/kaz-ai database."""
    from app.tools import timer_alarm
    monkeypatch.setattr(timer_alarm, "_DB_OVERRIDE", tmp_path / "timers-test.db")


@pytest.fixture(autouse=True)
def _isolate_live_kaz(tmp_path, monkeypatch):
    """Tests must never reach a running KAZ: point the HUD and control pipes at per-test names nobody listens on.

    Without this, a test that drives CopilotOverlay sent compact/not-on-top to the live HUD and shrank it behind
    other windows."""
    import uuid
    from app.core import control
    from app.core.ipc import IS_WINDOWS
    from app.ui import bridge
    for mod, name in ((bridge, "ui"), (control, "ai")):
        path = f"\\.\pipe\kaz-test-{name}-{uuid.uuid4().hex}" if IS_WINDOWS else str(tmp_path / f"kaz-{name}.sock")
        monkeypatch.setattr(mod, "SOCK_PATH", path)
