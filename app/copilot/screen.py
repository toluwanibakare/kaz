"""Screen Assist and select-an-area for the Interview Copilot.

Modes: off (never use the screen), manual (only when the caller hands over an
image), smart (capture only when the question needs visual context). Captures
reuse app.desktop.portal_screenshot, the Wayland-safe portal helper. Area
select crops a captured screenshot with ffmpeg, so no image library is needed.
On Windows the screenshot comes from mss, and without ffmpeg Pillow converts
and crops (both are declared extras: windows and vision).
"""
from __future__ import annotations
import asyncio
import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from app.core.launch import module_command

SCREEN_KEYWORDS = (
    "screen", "this", "that", "code", "error", "chart", "table", "shown",
    "display", "see", "look", "image", "window", "output", "line",
)

MODES = ("off", "manual", "smart")


def needs_screen(question: str) -> bool:
    """Smart-mode heuristic: does this question need to see the screen?"""
    lowered = (question or "").lower()
    return any(word in lowered for word in SCREEN_KEYWORDS)


def capture_screenshot() -> Optional[Path]:
    """One portal screenshot. None when the portal is unavailable or denied."""
    if sys.platform == "win32":
        try:
            from app.platform.windows import grab_screen_png
            return Path(grab_screen_png())
        except Exception:
            return None
    try:
        out = subprocess.check_output(
            module_command("app.desktop.portal_screenshot"),
            text=True, timeout=30, cwd=str(Path(__file__).resolve().parents[2]))
    except Exception:
        return None
    try:
        result = json.loads(out.strip().splitlines()[-1])
    except Exception:
        return None
    if result.get("ok") and result.get("path"):
        path = Path(result["path"])
        return path if path.exists() else None
    return None


def _pillow(src: Path, out: Path, box: Optional[tuple[int, int, int, int]] = None) -> bool:
    """ffmpeg-free convert (by out's suffix) and optional crop. False when Pillow is missing or fails."""
    try:
        from PIL import Image
        with Image.open(src) as im:
            (im.crop(box) if box else im).convert("RGB").save(out, quality=85)
        return True
    except Exception:
        return False


def to_jpeg_b64(image_path: str | Path) -> Optional[str]:
    """Convert an image to JPEG bytes and base64 it. None when ffmpeg (or Pillow) fails."""
    src = Path(image_path)
    if not src.exists():
        return None
    out = src.with_suffix(".jpg")
    if not shutil.which("ffmpeg"):
        return base64.b64encode(out.read_bytes()).decode() if _pillow(src, out) else None
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
                        "-q:v", "3", str(out)], check=True, timeout=30)
        return base64.b64encode(out.read_bytes()).decode()
    except Exception:
        return None


def capture_area(rect: tuple[int, int, int, int]) -> Optional[Path]:
    """Capture the screen and crop to rect (x, y, width, height)."""
    full = capture_screenshot()
    if full is None:
        return None
    x, y, w, h = rect
    out = full.with_name(f"{full.stem}-area{full.suffix}")
    if not shutil.which("ffmpeg"):
        return out if _pillow(full, out, (x, y, x + w, y + h)) else None
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(full),
                        "-vf", f"crop={w}:{h}:{x}:{y}", str(out)],
                       check=True, timeout=30)
    except Exception:
        return None
    return out if out.exists() else None


class ScreenAssist:
    def __init__(self, mode: str = "smart", router=None):
        if mode not in MODES:
            raise ValueError(f"screen_assist mode must be one of {MODES}")
        self.mode = mode
        self._router = router

    @property
    def router(self):
        if self._router is None:
            from app.ai.router import get_router
            self._router = get_router()
        return self._router

    async def describe(self, question: str, image_path: str | Path) -> str:
        """What the image shows that matters for the question. Transcribed, not solved: the answerer answers."""
        b64 = to_jpeg_b64(image_path)
        if b64 is None:
            return ""
        try:
            return (await self.router.cloud_vision(
                f"Write down what this screen shows that matters for this question: {question}\n"
                "Copy any problem statement, code, error message or table exactly. Do not answer or solve it.", b64)).strip()
        except Exception:
            return ""

    async def context_for(self, question: str, image: Optional[str | Path] = None) -> str:
        """Screen context for a question, or empty string when not used."""
        if self.mode == "off":
            return ""
        if self.mode == "manual":
            if image is None:
                return ""
            return await self.describe(question, image)
        if not needs_screen(question):
            return ""
        shot = image or capture_screenshot()
        if shot is None:
            return ""
        return await self.describe(question, shot)

    async def describe_selected_area(self, question: str, selector=None) -> str:
        """Drag a rectangle on screen, capture it, answer from that area.

        selector returns the dragged rect (x, y, w, h) or None when the user
        cancels; it defaults to the drag overlay in app.copilot.area_select.
        The crop reuses capture_area, so this adds no second capture path.
        Empty string when cancelled, when capture fails, or in off mode.
        The drag overlay blocks while it runs, so it is awaited in a thread
        to keep the audio loop going.
        """
        if self.mode == "off":
            return ""
        from app.copilot.area_select import select_area
        rect = await asyncio.to_thread(select_area, selector)
        if rect is None:
            return ""
        shot = capture_area(rect)
        if shot is None:
            return ""
        return await self.describe(question, shot)
