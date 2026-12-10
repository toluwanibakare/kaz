"""Windows HUD launcher: pipe detection, launch, skip when already running, and stop."""
from __future__ import annotations

import subprocess
import sys
import uuid

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows HUD launcher")


def test_ipc_exists_sees_live_pipe_only():
    import asyncio

    from app.core.ipc import ipc_exists

    name = "\\\\.\\pipe\\kaz-test-" + uuid.uuid4().hex

    async def check():
        assert not ipc_exists(name)
        [server] = await asyncio.get_running_loop().start_serving_pipe(asyncio.Protocol, name)
        try:
            assert ipc_exists(name)
        finally:
            server.close()

    asyncio.run(check())
    assert not ipc_exists("C:\\not-a-pipe")


class FakeProc:
    pid = 4242

    def __init__(self):
        self.alive = True

    def poll(self):
        return None if self.alive else 0


@pytest.fixture
def hud(monkeypatch, tmp_path):
    from app.ui import hud

    monkeypatch.setattr(hud, "_proc", None)
    monkeypatch.setattr(hud, "ipc_exists", lambda p: False)
    monkeypatch.setattr(hud, "get_config", lambda: type("C", (), {"get": lambda self, k, d=None: str(tmp_path / "kaz-ai.log")})())
    return hud


def test_start_launches_electron_and_logs_beside_kaz_log(hud, monkeypatch, tmp_path):
    launched = []
    monkeypatch.setattr(hud, "ELECTRON", tmp_path / "electron.exe")
    (tmp_path / "electron.exe").touch()
    monkeypatch.setattr(hud.subprocess, "Popen", lambda args, **kw: launched.append((args, kw)) or FakeProc())

    assert hud.start() is True
    assert hud.start() is True  # already running: no second launch
    assert len(launched) == 1
    args, kw = launched[0]
    assert args == [str(tmp_path / "electron.exe"), "."] and kw["cwd"] == str(hud.UI_DIR)
    assert (tmp_path / "hud.log").exists()


def test_start_skips_when_hud_already_running(hud, monkeypatch):
    monkeypatch.setattr(hud, "ipc_exists", lambda p: True)
    monkeypatch.setattr(hud.subprocess, "Popen", lambda *a, **k: pytest.fail("must not launch a second HUD"))
    assert hud.start() is True


def test_start_reports_missing_electron(hud, monkeypatch, tmp_path):
    monkeypatch.setattr(hud, "ELECTRON", tmp_path / "missing.exe")
    assert hud.start() is False


def test_stop_kills_only_its_own_process_tree(hud, monkeypatch):
    runs = []
    monkeypatch.setattr(hud.subprocess, "run", lambda args, **kw: runs.append(args))
    hud.stop()  # nothing started: nothing killed
    assert runs == []
    monkeypatch.setattr(hud, "_proc", FakeProc())
    hud.stop()
    assert runs == [["taskkill", "/PID", "4242", "/T", "/F"]] and hud._proc is None
