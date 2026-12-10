"""Web Push to the phone: mirrors KAZ's alerts (timers, battery, charger, meeting notes...) when the phone app is closed.

Keys: a VAPID key pair created on first use in the data folder (app.core.config.DATA_DIR; private key mode 600). Subscriptions are the
phone browsers that asked for notifications. Nothing is sent unless a phone subscribed.
"""
from __future__ import annotations
import asyncio
import base64
import json
import logging
import os
from pathlib import Path

from app.core.config import DATA_DIR

log = logging.getLogger("kaz-ai.push")

DIR = DATA_DIR
KEY_FILE = DIR / "vapid_private.pem"
SUBS_FILE = DIR / "push_subs.json"
VAPID_CLAIMS_SUB = "mailto:kaz-remote@example.com"   # required by the push services; not an address we use

def _private_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    DIR.mkdir(parents=True, exist_ok=True)
    if KEY_FILE.exists():
        return serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    return key

def public_key_b64() -> str:
    """Application server key in the URL-safe base64 form browsers expect."""
    from cryptography.hazmat.primitives import serialization
    raw = _private_key().public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

def _load() -> list[dict]:
    try:
        return json.loads(SUBS_FILE.read_text())
    except Exception:
        return []

def _save(subs: list[dict]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(SUBS_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(subs, f)

def add_subscription(sub: dict) -> None:
    if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://"):
        raise ValueError("bad subscription")
    subs = [s for s in _load() if s.get("endpoint") != sub["endpoint"]]
    subs.append(sub)
    _save(subs)

def remove_subscription(endpoint: str) -> None:
    _save([s for s in _load() if s.get("endpoint") != endpoint])

def has_subscribers() -> bool:
    return bool(_load())

def _send_blocking(title: str, body: str, tag: str) -> int:
    from pywebpush import webpush, WebPushException, Vapid
    _private_key()   # make sure the key file exists
    vapid = Vapid.from_pem(KEY_FILE.read_bytes())
    payload = json.dumps({"title": title, "body": body, "tag": tag})
    sent, keep = 0, []
    for sub in _load():
        try:
            r = webpush(subscription_info=sub, data=payload, vapid_private_key=vapid,
                        vapid_claims={"sub": VAPID_CLAIMS_SUB}, ttl=3600)
            log.info("Push to %s accepted (HTTP %s)", sub["endpoint"].split("/")[2], getattr(r, "status_code", "?"))
            sent += 1
            keep.append(sub)
        except WebPushException as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code in (404, 410):
                log.info("Dropping expired push subscription")
                continue   # gone: the phone removed the app or revoked permission
            log.warning("Push failed (%s): %s", code, e)
            keep.append(sub)
        except Exception as e:
            log.warning("Push failed: %s", e)
            keep.append(sub)
    _save(keep)
    return sent

async def notify(title: str, body: str, tag: str = "kaz") -> int:
    """Send a notification to every subscribed phone. Never raises; returns how many were sent."""
    if not has_subscribers():
        return 0
    try:
        return await asyncio.to_thread(_send_blocking, title, body[:300], tag)
    except Exception as e:
        log.warning("Push error: %s", e)
        return 0

def notify_nowait(title: str, body: str, tag: str = "kaz") -> None:
    """Fire-and-forget from code that may or may not be inside the event loop."""
    try:
        from app.core.config import get_config
        if not get_config().get("remote.push", True):
            return
        asyncio.get_running_loop().create_task(notify(title, body, tag))
    except RuntimeError:
        pass
