"""Checks an API key with one quick read-only call to its own provider, so typos are caught at setup time."""
from __future__ import annotations
import httpx

TIMEOUT = 10.0

async def _status(method: str, url: str, **kw) -> int:
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        return (await c.request(method, url, **kw)).status_code

async def check(name: str, value: str, extra: str = "") -> str:
    """"ok", "rejected" (the provider refused the key) or "unreachable" (couldn't tell: offline, timeout,
    provider error). extra is the Spotify client secret when checking the client id."""
    try:
        if name == "GROQ_API_KEY":
            code = await _status("GET", "https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {value}"})
        elif name == "GEMINI_API_KEY":
            code = await _status("GET", "https://generativelanguage.googleapis.com/v1beta/models", headers={"x-goog-api-key": value})
        elif name == "OPENROUTER_API_KEY":
            code = await _status("GET", "https://openrouter.ai/api/v1/auth/key", headers={"Authorization": f"Bearer {value}"})
        elif name == "SPOTIFY_CLIENT_ID":
            code = await _status("POST", "https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"},
                                 auth=(value, extra))
        else:
            return "unreachable"
    except httpx.HTTPError:
        return "unreachable"
    if code == 200:
        return "ok"
    return "rejected" if code in (400, 401, 403) else "unreachable"
