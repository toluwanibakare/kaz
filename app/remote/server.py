"""Phone remote: a tiny authenticated web server so you can talk to KAZ from your phone.

It listens on 127.0.0.1 only. `tailscale serve` puts HTTPS in front of it for devices on your private tailnet, so it is
never reachable from the open internet. Every request needs the pairing token (kept in remote_token in the data folder,
mode 600). The page hands the token over in the URL fragment (never sent to any server or written to logs) and stores it
in the phone's browser.
"""
from __future__ import annotations
import asyncio
import hmac
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Awaitable, Callable

from aiohttp import web

from app.core.config import DATA_DIR

log = logging.getLogger("kaz-ai.remote")

TOKEN_FILE = DATA_DIR / "remote_token"
WEB_DIR = Path(__file__).parent / "web"
# Public, non-sensitive files only (the app shell). Everything under /api/ needs the token.
STATIC_FILES = {"sw.js", "icon-192.png", "icon-512.png", "apple-touch-icon.png", "favicon.ico", "favicon.svg", "icon.svg"}
MAX_TEXT = 2000
MAX_SHOTS = 30   # screenshots the phone can still open in full
REPLY_TIMEOUT = 90

def get_token(create: bool = True) -> str | None:
    try:
        t = TOKEN_FILE.read_text().strip()
        if t:
            return t
    except OSError:
        pass
    if not create:
        return None
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    t = secrets.token_urlsafe(32)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(t)
    return t

class CaptureTTS:
    """Stands in for the speaker: collects what KAZ would say so it can be sent back to the phone as text."""
    def __init__(self):
        self.parts: list[str] = []
    async def speak(self, text: str, **kwargs):
        self.parts.append(text)
    async def speak_sentences(self, text: str):
        self.parts.append(text)
    def interrupt(self):
        pass

class RemoteServer:
    def __init__(self, run_command: Callable[[str, CaptureTTS], Awaitable[str]], is_quiet: Callable[[], bool],
                 transcribe: Callable[[str], Awaitable[str]] | None = None,
                 synth: Callable[[str], Awaitable[bytes | None]] | None = None,
                 media: Callable[[str], Awaitable[bool]] | None = None,
                 power: Callable[[str], Awaitable[bool]] | None = None, host: str = "127.0.0.1", port: int = 8765):
        self.run_command = run_command
        self.transcribe = transcribe
        self.synth = synth      # text -> m4a bytes (KAZ's own voice) so spoken replies sound like KAZ
        self.media = media
        self.power = power   # action -> ok: "sleep" (standby) / "wake"
        self.is_quiet = is_quiet
        self.host, self.port = host, port
        self._token = get_token()
        self._busy = asyncio.Lock()
        self._code: dict | None = None   # one-time pairing code: {code, expires, fails}
        self._fails: dict[str, list[float]] = {}
        self._idempotency: dict[str, tuple[str, dict]] = {}
        self._runner: web.AppRunner | None = None
        self._last_shot: str | None = None
        self._shots: dict[str, str] = {}   # random id -> screenshot path; only these files are ever served

    # ---- auth ----
    def _client(self, request: web.Request) -> str:
        return request.headers.get("X-Forwarded-For", request.remote or "?").split(",")[0].strip()

    def _authorized(self, request: web.Request) -> bool:
        ip = self._client(request)
        now = time.time()
        recent = [t for t in self._fails.get(ip, []) if now - t < 60]
        self._fails[ip] = recent
        if len(recent) >= 5:
            return False  # locked out for a minute after 5 wrong tokens
        got = request.headers.get("Authorization", "")
        got = got[7:] if got.startswith("Bearer ") else ""
        if got and hmac.compare_digest(got.encode(), self._token.encode()):
            return True
        recent.append(now)
        return False

    # ---- handlers ----
    async def _index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    async def _settings_page(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB_DIR / "settings.html", headers={"Cache-Control": "no-store"})

    async def _settings_get(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        from app.core.settings_store import load_settings_payload
        return web.json_response(load_settings_payload())

    async def _settings_post(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        import hashlib, json as _json
        raw_body = await request.read()
        req_hash = hashlib.sha256(raw_body).hexdigest()
        idem_key = request.headers.get("Idempotency-Key", "").strip()
        if idem_key and idem_key in self._idempotency:
            prev_hash, prev_resp = self._idempotency[idem_key]
            if prev_hash != req_hash:
                return web.json_response({"error": "Idempotency-Key reused with different payload"}, status=422)
            return web.json_response(prev_resp)
        try:
            from app.core.settings_store import SettingsUpdate, save_settings_payload
            payload = SettingsUpdate(**_json.loads(raw_body.decode("utf-8") or "{}"))
            saved = save_settings_payload(payload)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=400)
        if idem_key:
            self._idempotency[idem_key] = (req_hash, saved)
        return web.json_response(saved)

    async def _status(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        return web.json_response({"ok": True, "standby": bool(self.is_quiet())})

    async def _shot_for(self, since: float) -> dict:
        """If a screenshot was saved during this request (since = time before run_command), attach a small thumbnail
        and remember the file so the phone can fetch the full image. Never raises."""
        try:
            from app.desktop.screenshot import latest_screenshot
            p = latest_screenshot()
            if not p or p.stat().st_mtime < since:
                return {}
            thumb = await asyncio.to_thread(self._thumb, str(p))
            self._last_shot = str(p)
            sid = secrets.token_urlsafe(9)
            self._shots[sid] = str(p)
            while len(self._shots) > MAX_SHOTS:
                self._shots.pop(next(iter(self._shots)))
            return {"screenshot": {"thumb": thumb, "id": sid, "name": p.name, "taken_at": p.stat().st_mtime}}
        except Exception as e:
            log.warning("screenshot attach failed: %s", e)
            return {}

    @staticmethod
    def _thumb(path: str, max_side: int = 480) -> str:
        import base64, io
        from PIL import Image
        im = Image.open(path).convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=70)
        return base64.b64encode(buf.getvalue()).decode()

    async def _screenshot_latest(self, request: web.Request) -> web.StreamResponse:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        if not self._last_shot or not Path(self._last_shot).exists():
            return web.json_response({"error": "none"}, status=404)
        return web.FileResponse(self._last_shot, headers={"Cache-Control": "no-store"})

    async def _screenshot_get(self, request: web.Request) -> web.StreamResponse:
        """The full image of one screenshot shown in the phone chat, by the id it was given there."""
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        path = self._shots.get(request.match_info["sid"])
        if not path or not Path(path).exists():
            return web.json_response({"error": "none"}, status=404)
        return web.FileResponse(path, headers={"Cache-Control": "no-store",
                                               "Content-Disposition": f'inline; filename="{Path(path).name}"'})

    async def _text(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"error": "bad request"}, status=400)
        text = str(data.get("text", "")).strip()[:MAX_TEXT]
        if not text:
            return web.json_response({"error": "empty"}, status=400)
        from app.core.config import get_config
        user_name = get_config().user_name
        if self.is_quiet():
            return web.json_response({"reply": f"I'm in standby. Wake me on the laptop with {get_config().hotkey_spoken}, {user_name}."})
        if self._busy.locked():
            return web.json_response({"error": "busy"}, status=429)
        since = time.time()
        async with self._busy:
            cap = CaptureTTS()
            try:
                returned = await asyncio.wait_for(self.run_command(text, cap), REPLY_TIMEOUT)
            except asyncio.TimeoutError:
                return web.json_response({"reply": f"That took too long, {user_name}. Try again."})
            except Exception as e:
                log.warning("remote command failed: %s", e)
                return web.json_response({"reply": "Sorry, something went wrong."})
        reply = " ".join(p.strip() for p in cap.parts if p and p.strip()) or (returned or "").strip() or "Done."
        extra = await self._audio_for(reply) if data.get("voice") else {}
        extra.update(await self._shot_for(since))
        return web.json_response({"reply": reply, **extra})

    async def _voice(self, request: web.Request) -> web.Response:
        """A recorded voice message (audio/mp4 from iPhone Safari, audio/webm from Chrome): transcribe, run, reply."""
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        if not self.transcribe:
            return web.json_response({"error": "voice unavailable"}, status=501)
        from app.core.config import get_config
        user_name = get_config().user_name
        if self.is_quiet():
            return web.json_response({"heard": "", "reply": f"I'm in standby. Wake me on the laptop with {get_config().hotkey_spoken}, {user_name}."})
        ctype = (request.content_type or "").lower()
        ext = next((e for k, e in (("mp4", "m4a"), ("aac", "m4a"), ("webm", "webm"), ("ogg", "ogg"), ("wav", "wav"), ("mpeg", "mp3")) if k in ctype), None)
        if not ext:
            return web.json_response({"error": "unsupported audio"}, status=415)
        body = await request.read()
        if len(body) < 1500:
            return web.json_response({"heard": "", "reply": f"I didn't catch that, {user_name}."})
        if self._busy.locked():
            return web.json_response({"error": "busy"}, status=429)
        since = time.time()
        async with self._busy:
            import tempfile
            with tempfile.TemporaryDirectory(prefix="kaz-remote-") as d:
                path = os.path.join(d, f"voice.{ext}")
                Path(path).write_bytes(body)
                try:
                    heard = (await self.transcribe(path)).strip()
                except Exception as e:
                    log.warning("remote transcription failed: %s", e)
                    heard = ""
            if not heard or heard.startswith("[STT"):
                return web.json_response({"heard": "", "reply": f"I didn't catch that, {user_name}. Try again."})
            cap = CaptureTTS()
            try:
                returned = await asyncio.wait_for(self.run_command(heard, cap), REPLY_TIMEOUT)
            except asyncio.TimeoutError:
                return web.json_response({"heard": heard, "reply": f"That took too long, {user_name}. Try again."})
            except Exception as e:
                log.warning("remote command failed: %s", e)
                return web.json_response({"heard": heard, "reply": "Sorry, something went wrong."})
        reply = " ".join(p.strip() for p in cap.parts if p and p.strip()) or (returned or "").strip() or "Done."
        extra = await self._audio_for(reply)
        extra.update(await self._shot_for(since))
        return web.json_response({"heard": heard, "reply": reply, **extra})

    async def _audio_for(self, reply: str) -> dict:
        """KAZ's voice for the reply as base64 m4a (keeps the phone independent of any robotic browser voice)."""
        import base64
        if not self.synth:
            return {}
        try:
            data = await asyncio.wait_for(self.synth(reply), 25)
        except Exception as e:
            log.warning("remote synth failed: %s", e)
            return {}
        if not data:
            return {}
        return {"audio": base64.b64encode(data).decode(), "audio_type": "audio/wav" if data[:4] == b"RIFF" else "audio/mp4"}

    async def _state(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        music = {"playing": False, "paused": False, "title": "", "artist": ""}
        try:
            from app.desktop.music_watch import now_playing
            music = await now_playing()
        except Exception:
            pass
        from app.remote import push
        try:
            from app.desktop.system_monitor import get_battery_info
            cap, stat = get_battery_info()
            battery = {"percent": cap, "charging": stat in ("Charging", "Full")}
        except Exception:
            battery = None
        return web.json_response({"ok": True, "standby": bool(self.is_quiet()), "music": music, "push": push.has_subscribers(), "battery": battery})

    async def _media(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            body = await request.json()
            action = str(body.get("action", ""))
        except Exception:
            return web.json_response({"error": "bad request"}, status=400)
        if action == "volume" and not self.is_quiet():
            try:
                value = float(body.get("value"))
            except (TypeError, ValueError):
                return web.json_response({"error": "bad request"}, status=400)
            from app.desktop.music_watch import set_volume
            got = await set_volume(value)
            return web.json_response({"ok": got is not None, "volume": got})
        if action not in ("play", "pause", "next", "previous") or not self.media or self.is_quiet():
            return web.json_response({"error": "unavailable"}, status=400)
        return web.json_response({"ok": bool(await self.media(action))})

    async def _power(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        if not self.power:
            return web.json_response({"error": "unavailable"}, status=501)
        try:
            action = str((await request.json()).get("action", ""))
        except Exception:
            return web.json_response({"error": "bad request"}, status=400)
        if action not in ("sleep", "wake"):
            return web.json_response({"error": "bad request"}, status=400)
        if action == "sleep" and self.is_quiet():
            return web.json_response({"ok": True, "standby": True})   # already asleep
        if action == "wake" and not self.is_quiet():
            return web.json_response({"ok": True, "standby": False})  # already awake
        ok = await self.power(action)
        return web.json_response({"ok": ok, "standby": self.is_quiet()})

    async def _push_key(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        from app.remote import push
        return web.json_response({"key": push.public_key_b64()})

    async def _push_subscribe(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        from app.remote import push
        try:
            push.add_subscription(await request.json())
        except Exception:
            return web.json_response({"error": "bad subscription"}, status=400)
        log.info("Phone subscribed to notifications")
        asyncio.create_task(push.notify("KAZ", "Notifications are on. I'll tell you when something needs you.", "kaz-welcome"))
        return web.json_response({"ok": True})

    async def _push_unsubscribe(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        from app.remote import push
        try:
            push.remove_subscription(str((await request.json()).get("endpoint", "")))
        except Exception:
            pass
        return web.json_response({"ok": True})

    def new_code(self) -> str:
        """A one-time 6-digit code (valid 5 minutes) that pairs one more device, e.g. the iPhone home-screen app."""
        self._code = {"code": f"{secrets.randbelow(10**6):06d}", "expires": time.time() + 300, "fails": 0}
        return self._code["code"]

    async def _pair_new(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        return web.json_response({"code": self.new_code(), "expires_in": 300})

    async def _pair(self, request: web.Request) -> web.Response:
        """Exchange a valid one-time code for the pairing key. 5 wrong tries kill the code; per-IP lockout also applies."""
        ip = self._client(request)
        now = time.time()
        recent = [t for t in self._fails.get(ip, []) if now - t < 60]
        self._fails[ip] = recent
        if len(recent) >= 5:
            return web.json_response({"error": "too many tries"}, status=429)
        try:
            given = str((await request.json()).get("code", "")).strip()
        except Exception:
            return web.json_response({"error": "bad request"}, status=400)
        c = self._code
        if not c or now > c["expires"]:
            self._code = None
            recent.append(now)
            return web.json_response({"error": "no code"}, status=400)
        if given and hmac.compare_digest(given.encode(), c["code"].encode()):
            self._code = None   # single use
            return web.json_response({"token": self._token})
        recent.append(now)
        c["fails"] += 1
        if c["fails"] >= 5:
            self._code = None
        return web.json_response({"error": "wrong code"}, status=400)

    async def _manifest(self, request: web.Request) -> web.Response:
        """The install manifest. If the request carries the valid pairing key (?t=), the installed app's start URL carries it
        too: an iPhone home-screen app has its own empty storage and could not otherwise pair itself."""
        import json
        m = json.loads((WEB_DIR / "manifest.webmanifest").read_text())
        t = request.query.get("t", "")
        if t and hmac.compare_digest(t.encode(), self._token.encode()):
            m["start_url"] = f"/?t={t}"
            m["id"] = "/kaz"
        return web.Response(text=json.dumps(m), content_type="application/manifest+json", headers={"Cache-Control": "no-store"})

    async def _static(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if name not in STATIC_FILES:
            raise web.HTTPNotFound()
        return web.FileResponse(WEB_DIR / name, headers={"Cache-Control": "no-cache"})

    async def start(self):
        app = web.Application(client_max_size=8_000_000)
        app.router.add_get("/", self._index)
        app.router.add_get("/settings", self._settings_page)
        app.router.add_get("/api/settings", self._settings_get)
        app.router.add_post("/api/settings", self._settings_post)
        app.router.add_get("/api/status", self._status)
        app.router.add_post("/api/text", self._text)
        app.router.add_post("/api/voice", self._voice)
        app.router.add_post("/api/pair/new", self._pair_new)
        app.router.add_post("/api/pair", self._pair)
        app.router.add_get("/api/state", self._state)
        app.router.add_get("/api/screenshot/latest", self._screenshot_latest)
        app.router.add_get("/api/screenshot/{sid}", self._screenshot_get)
        app.router.add_post("/api/media", self._media)
        app.router.add_post("/api/power", self._power)
        app.router.add_get("/api/push/key", self._push_key)
        app.router.add_post("/api/push/subscribe", self._push_subscribe)
        app.router.add_post("/api/push/unsubscribe", self._push_unsubscribe)
        app.router.add_get("/manifest.webmanifest", self._manifest)
        app.router.add_get("/{name}", self._static)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.host, self.port).start()
        log.info("Phone remote listening on http://%s:%d (localhost only; expose with `tailscale serve`)", self.host, self.port)

    async def stop(self):
        if self._runner:
            await self._runner.cleanup()
