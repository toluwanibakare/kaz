"""Screen tools: screenshot to clipboard (like Print Screen) and screen reading with a vision model."""
from __future__ import annotations
import asyncio
import base64
import io
import os
import shutil
import sys
import time
from pathlib import Path
from pydantic import BaseModel, Field
from app.desktop.screenshot import capture_screen, copy_image_to_clipboard, save_to_pictures, press_print_screen, shell_screenshot

class ScreenshotArgs(BaseModel):
    mode: str = Field(default="screen", description="'screen' = whole screen to clipboard; 'area' = open the Print Screen picker to choose a region or window")

class ReadScreenArgs(BaseModel):
    query: str = "Describe what is on my screen in detail."

async def take_screenshot_tool(args: ScreenshotArgs):
    mode = (args.mode or "screen").lower()
    if sys.platform == "win32":
        from app.desktop import screenshot_windows
        return await asyncio.to_thread(screenshot_windows.take, mode)
    if any(k in mode for k in ("area", "region", "select", "window", "part", "crop")):
        ok, msg = press_print_screen()
        return ok, "Select the area you want and it will be copied to your clipboard." if ok else msg

    # Preferred: press GNOME's own Shift+Print. It flashes, saves the file and sets the clipboard itself, like real Print Screen.
    ok, saved_path = await shell_screenshot()
    if ok:
        return True, "Screenshot taken and copied to your clipboard."

    # Backup: portal capture + wl-copy (clipboard focus can be refused by GNOME, so this is less reliable).
    ok, path = await capture_screen()
    if not ok:
        return False, path
    try:
        saved = save_to_pictures(path)
        copied = copy_image_to_clipboard(path)
    finally:
        shutil.rmtree(Path(path).parent, ignore_errors=True)
    if copied:
        return True, "Screenshot taken and copied to your clipboard."
    return True, f"Screenshot saved to {saved.name}, but I couldn't copy it to the clipboard."

def _downscale_b64(path: str, max_side: int = 1280) -> str:
    from PIL import Image
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()

OCR_MIN_CHARS = 25
VISUAL_WORDS = ("color", "colour", "look like", "looks like", "picture", "image", "photo", "icon", "logo",
                "design", "chart", "graph", "diagram", "video", "wallpaper", "theme", "layout")

def _cloud_vision_ready() -> bool:
    """True when a cloud vision model (Gemini) can read screenshots directly: better than OCR, about 8 seconds."""
    try:
        from app.core.config import get_config
        from app.ai.router import get_router
        cfg = get_config()
        return bool(cfg.get("privacy.cloud_ai", False)) and cfg.get("ai.vision_provider", "auto") != "local" \
            and "gemini" in get_router().providers and get_router()._available("gemini")
    except Exception:
        return False

def _wants_vision(query: str) -> bool:
    q = query.lower()
    return any(w in q for w in VISUAL_WORDS)

async def _ocr_lines(path: str) -> list[dict]:
    """Text lines on screen, top to bottom, via a short-lived helper process. [] if OCR is unavailable or fails."""
    import json
    import sys
    from app.core.launch import module_command
    from app.desktop.screenshot import PROJECT_ROOT
    proc = await asyncio.create_subprocess_exec(
        *module_command("app.desktop.ocr_helper", path), cwd=str(PROJECT_ROOT),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=45)
        res = json.loads(out.decode().strip().splitlines()[-1])
        return res.get("lines", []) if res.get("ok") else []
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        return []

async def _answer_from_text(query: str, text: str) -> tuple[bool, str]:
    from app.ai.router import get_router
    try:
        from app.desktop.windows import get_active_app, get_window_title
        window = f"{get_active_app() or 'unknown app'} - {get_window_title() or ''}".strip(" -")
    except Exception:
        window = "unknown"
    system = ("You are KAZ, reading TMB's screen for him. You are given text extracted by OCR from a screenshot, in "
              "top-to-bottom order; the layout may be jumbled and a few words misread. Answer the question in 2 to 4 short "
              "spoken sentences: plain words, no markdown, no emojis, no lists. Say what is on screen when asked, quote "
              "exact text only when needed, and if the text does not contain the answer, say so. Never invent anything.")
    try:
        resp = await get_router().generate_fast(
            f"Active window: {window}\nQuestion: {query}\n\nScreen text:\n{text}", system=system, max_tokens=300)
        if resp.text:
            return True, resp.text.strip()
    except Exception:
        pass
    return False, ""

async def read_screen_tool(args: ReadScreenArgs):
    """Capture the screen and answer a question about it. Text questions use OCR + the language model (fast, private
    until the answer step); visual questions, or screens with almost no text, use a vision model. The image is deleted."""
    ok, path = await capture_screen()
    if not ok:
        return False, f"I couldn't capture the screen: {path}"
    try:
        if not _wants_vision(args.query) and not _cloud_vision_ready():
            # No cloud vision available: read the text off the screen (OCR) and answer from that.
            lines = await _ocr_lines(path)
            text = "\n".join(l["text"] for l in lines)[:6000]
            if len(text) >= OCR_MIN_CHARS:
                done, answer = await _answer_from_text(args.query, text)
                if done:
                    return True, answer
        try:
            b64 = _downscale_b64(path)
        except Exception as e:
            return False, f"I couldn't process the screenshot: {e}"
    finally:
        shutil.rmtree(Path(path).parent, ignore_errors=True)

    from app.core.config import get_config
    cfg = get_config()
    prompt = ("You are KAZ, looking at TMB's desktop screenshot. Answer the question concisely in plain spoken sentences, "
              f"no emojis, no markdown. Do not invent things you can't see.\nQuestion: {args.query}")

    mode = cfg.get("ai.vision_provider", "auto")  # local | openrouter | auto (local first, OpenRouter as the fallback)
    cloud_ok = cfg.get("privacy.cloud_ai", False) and mode in ("auto", "cloud", "openrouter", "gemini")
    local_ok = mode in ("auto", "local") and time.monotonic() >= _local_vision_down_until[0]

    errors = []
    if cloud_ok:
        try:
            return True, await _vision_cloud(cfg, prompt, b64)
        except Exception as e:
            errors.append(f"cloud: {e}")
    if local_ok:
        try:
            return True, await _vision_local(cfg, prompt, b64, timeout=300 if not cloud_ok else cfg.get("ai.vision_local_timeout", 30))
        except Exception as e:
            errors.append(f"local: {type(e).__name__}")
    return False, "I couldn't read the screen (" + "; ".join(errors or ["no vision model is enabled"]) + ")."

_local_vision_down_until = [0.0]

async def _vision_local(cfg, prompt: str, b64: str, timeout: float) -> str:
    from app.ai.ollama import OllamaProvider
    prov = OllamaProvider(host=cfg.ai_host, timeout=timeout)
    try:
        model = cfg.model_config("vision").get("name") or "gemma3:4b"
        resp = await asyncio.wait_for(prov.generate(prompt, images=[b64], model=model, max_tokens=200), timeout=timeout)
    finally:
        await prov.close()
    if not resp.text:
        raise RuntimeError("empty answer")
    return resp.text.strip()

async def _vision_cloud(cfg, prompt: str, b64: str) -> str:
    """Cloud vision through the router's vision chain (Gemini first)."""
    from app.ai.router import get_router
    return await get_router().cloud_vision(prompt, b64)
