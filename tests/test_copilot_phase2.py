"""Tests for Interview Copilot phase 2: Screen Assist, CV, overlay, stealth.
No network, no PipeWire, no portal; ffmpeg only for the area-crop test."""
import io
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from app.copilot.cv import CVStore, parse_cv
from app.copilot.overlay import CopilotOverlay
from app.copilot.screen import ScreenAssist, capture_area, needs_screen
from app.copilot.stealth import StealthWatcher, capture_active


# ---- CV ----
def test_cv_plain_text(tmp_path):
    path = tmp_path / "cv.txt"
    path.write_text("Toluwani Bakare\nFull stack developer\nBuilt Zyntract in 2026\n")
    data = parse_cv(path)
    assert data.loaded is True
    assert "Zyntract" in data.context()
    assert "Full stack developer" in data.lines


def test_cv_missing_file():
    assert parse_cv("/tmp/does-not-exist-cv.pdf").loaded is False


def _make_docx(path: Path, lines: list[str]) -> None:
    paras = "".join(f"<w:p><w:r><w:t>{ln}</w:t></w:r></w:p>" for ln in lines)
    xml = ('<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
           f'wordprocessingml/2006/main"><w:body>{paras}</w:body></w:document>')
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml)


def test_cv_docx(tmp_path):
    path = tmp_path / "cv.docx"
    _make_docx(path, ["Toluwani Bakare", "Led onboarding redesign, drop-off down 18%"])
    data = parse_cv(path)
    assert data.loaded is True
    assert "18%" in data.text


def test_cv_store_context_truncates(tmp_path):
    store = CVStore()
    assert store.loaded is False
    assert store.context() == ""
    path = tmp_path / "cv.txt"
    path.write_text("x" * 5000)
    store.load(path)
    assert store.loaded is True
    assert len(store.context()) == 4000
    store.clear()
    assert store.loaded is False


# ---- Screen Assist ----
def test_needs_screen():
    assert needs_screen("Why does this error appear on screen?") is True
    assert needs_screen("What is in the table shown here?") is True
    assert needs_screen("Tell me about yourself") is False


@pytest.mark.asyncio
async def test_screen_assist_off_never_captures():
    assist = ScreenAssist(mode="off")
    assert await assist.context_for("What is on the screen?") == ""


@pytest.mark.asyncio
async def test_screen_assist_manual_needs_image():
    assist = ScreenAssist(mode="manual")
    assert await assist.context_for("What is on the screen?") == ""


def _test_png(path):
    """A 320x240 test image via ffmpeg, else Pillow (screen.py works with either)."""
    if shutil.which("ffmpeg"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                        "-i", "testsrc=size=320x240:duration=0.1", "-frames:v", "1", str(path)],
                       check=True, timeout=30)
    else:
        Image = pytest.importorskip("PIL.Image")
        Image.new("RGB", (320, 240), (40, 120, 200)).save(path)


class FakeRouter:
    def __init__(self, reply="The table shows Referrals at $5 per lead."):
        self.reply = reply
        self.calls = []

    async def cloud_vision(self, prompt, b64):
        self.calls.append(prompt)
        return self.reply


@pytest.mark.asyncio
async def test_screen_assist_smart_describes(tmp_path, monkeypatch):
    img = tmp_path / "shot.png"
    _test_png(img)
    router = FakeRouter()
    assist = ScreenAssist(mode="smart", router=router)
    monkeypatch.setattr("app.copilot.screen.capture_screenshot", lambda: img)
    context = await assist.context_for("Which channel has the lowest cost per lead in the table on screen?")
    assert "Referrals" in context
    assert router.calls and "lowest cost" in router.calls[0]


@pytest.mark.asyncio
async def test_screen_assist_smart_skips_plain_questions(monkeypatch):
    called = []
    monkeypatch.setattr("app.copilot.screen.capture_screenshot",
                        lambda: called.append(True) or None)
    assist = ScreenAssist(mode="smart", router=FakeRouter())
    assert await assist.context_for("Tell me about yourself") == ""
    assert called == []


def test_capture_area_crops(tmp_path, monkeypatch):
    img = tmp_path / "shot.png"
    _test_png(img)
    monkeypatch.setattr("app.copilot.screen.capture_screenshot", lambda: img)
    cropped = capture_area((10, 10, 100, 80))
    assert cropped is not None and cropped.exists() and cropped.stat().st_size > 0


# ---- overlay ----
class FakeOverlay:
    def __init__(self):
        self.shown = []
        self.hidden = 0

    def show(self, state, text=""):
        self.shown.append((state, text))

    def hide(self):
        self.hidden += 1


def test_overlay_state_tracking():
    fake = FakeOverlay()
    overlay = CopilotOverlay(overlay=fake)
    assert overlay.always_on_top is True
    assert overlay.compact is False
    overlay.set_compact(True)
    assert overlay.compact is True
    overlay.set_always_on_top(False)
    assert overlay.always_on_top is False
    overlay.show_answer("Use an idempotency key.")
    assert overlay.visible is True
    assert fake.shown == [("Listening", "Use an idempotency key.")]
    overlay.hide()
    assert overlay.visible is False
    assert fake.hidden == 1


# ---- stealth ----
def test_capture_active_detection():
    assert capture_active([]) is False
    nodes = [{"info": {"props": {"media.class": "Stream/Input/Video",
                                 "application.name": "xdg-desktop-portal"}}}]
    assert capture_active(nodes) is True
    audio = [{"info": {"props": {"media.class": "Stream/Output/Audio"}}}]
    assert capture_active(audio) is False


def test_stealth_watcher_unavailable(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert StealthWatcher.available() is False
    watcher = StealthWatcher(on_hide=lambda: None, on_show=lambda: None)
    assert watcher.start() is False
    assert "unavailable" in watcher.status()


def test_stealth_watcher_hides_and_shows(monkeypatch):
    import app.copilot.stealth as stealth_mod
    states = {"hide": 0, "show": 0}
    watcher = StealthWatcher(on_hide=lambda: states.__setitem__("hide", 1),
                             on_show=lambda: states.__setitem__("show", 1),
                             poll_seconds=0.05)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/pw-dump")
    calls = {"n": 0}

    def fake_dump():
        calls["n"] += 1
        if calls["n"] <= 2:
            return [{"info": {"props": {"media.class": "Stream/Input/Video"}}}]
        return []

    monkeypatch.setattr(stealth_mod, "_pw_dump", fake_dump)
    assert watcher.start() is True
    import time
    time.sleep(1.6)  # poll interval clamps to 0.5s, so allow several polls
    watcher.stop()
    assert states["hide"] == 1
    assert states["show"] == 1
