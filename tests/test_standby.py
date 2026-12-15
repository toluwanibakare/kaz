import pytest
from app import main as kmain

@pytest.mark.parametrize("phrase", [
    "shutdown Kaz", "Shut down Kaz.", "turn off kaz", "Kaz, shut down", "switch yourself off", "turn yourself off",
    "shut down cars", "go to sleep", "shutdown", "power off kaz", "kaz go offline",
])
def test_shutdown_phrases(phrase):
    assert kmain._is_shutdown_phrase(phrase)

@pytest.mark.parametrize("phrase", [
    "turn off the alarm", "turn off the lights", "stop all the alarms", "can you turn down the volume",
    "what's the weather", "take a screenshot", "open spotify", "shut the door", "put my pc to sleep",
])
def test_not_shutdown_phrases(phrase):
    assert not kmain._is_shutdown_phrase(phrase)

class FakeTTS:
    interrupted = 0
    def interrupt(self): self.interrupted += 1

@pytest.mark.asyncio
async def test_standby_then_wake(tmp_path, monkeypatch):
    flag = tmp_path / "standby"
    calls = []
    monkeypatch.setattr(kmain, "STANDBY_FLAG", flag)
    monkeypatch.setattr(kmain, "_hud_service", calls.append)
    monkeypatch.setattr(kmain, "_quiet", False)
    monkeypatch.setattr("app.ui.bridge.send", lambda e: False)
    monkeypatch.setattr("app.core.ipc.ipc_exists", lambda p: True)  # pretend the HUD socket is up

    await kmain._enter_standby(FakeTTS())
    assert kmain.is_quiet() and flag.exists() and calls == ["stop"]

    await kmain._wake()
    assert not kmain.is_quiet() and not flag.exists() and calls == ["stop", "start"]

@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_hud_service_uses_systemd_on_linux_and_hud_module_on_windows(monkeypatch, platform):
    from app.ui import hud
    calls = []
    monkeypatch.setattr(kmain.sys, "platform", platform)
    monkeypatch.setattr(kmain, "_systemctl_user", lambda action, unit: calls.append(("systemctl", action, unit)))
    monkeypatch.setattr(hud, "start", lambda: calls.append(("hud", "start")))
    monkeypatch.setattr(hud, "stop", lambda: calls.append(("hud", "stop")))
    kmain._hud_service("stop")
    kmain._hud_service("start")
    if platform == "linux":
        assert calls == [("systemctl", "stop", "kaz-ui.service"), ("systemctl", "start", "kaz-ui.service")]
    else:
        assert calls == [("hud", "stop"), ("hud", "start")]

@pytest.mark.asyncio
async def test_monitor_is_silent_in_standby():
    from app.desktop.system_monitor import SystemMonitor
    spoken = []
    class TTS:
        async def speak(self, m): spoken.append(m)
    mon = SystemMonitor(is_quiet=lambda: True)
    await mon._speak_and_notify("Boss, your charger was unplugged.", "Charger Unplugged", TTS(), None)
    assert spoken == []

@pytest.mark.asyncio
async def test_typed_message_runs_and_replies_in_card(monkeypatch):
    from types import SimpleNamespace
    replies, updates = [], []
    monkeypatch.setattr("app.ui.bridge.send", lambda e: replies.append(e) or True)
    async def fake_process(cmd, overlay, tts, reg, router):
        await tts.speak("Here is the answer.")
        return "Here is the answer."
    monkeypatch.setattr(kmain, "process_user_command", fake_process)
    monkeypatch.setattr(kmain, "_quiet", False)
    monkeypatch.setattr(kmain, "_text_task", None)
    overlay = SimpleNamespace(update=lambda *a, **k: updates.append(a))
    ctx = SimpleNamespace(tts=None, overlay=overlay, reg=None, router=None)

    assert await kmain._handle_typed(ctx, "what is fedora") == "ok"
    await kmain._text_task
    assert {"type": "reply", "text": "Here is the answer."} in replies   # shown in the card, not spoken

@pytest.mark.asyncio
async def test_typing_ignored_in_standby(monkeypatch):
    monkeypatch.setattr(kmain, "_quiet", True)
    assert await kmain._handle_typed(None, "hello") == "standby"
