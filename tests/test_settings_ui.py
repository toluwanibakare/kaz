"""Tests for KAZ Settings store, endpoints, and idempotency."""
from __future__ import annotations

import stat
import sys
import pytest

from app.core.settings_store import (
    SettingsUpdate,
    load_settings_payload,
    save_settings_payload,
)


@pytest.fixture(autouse=True)
def _no_user_name_env(monkeypatch):
    monkeypatch.delenv("KAZ_USER_NAME", raising=False)   # a local .env may set it, and it overrides the config


def test_load_settings_masks_secrets(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=gsk_supersecret_1234\nEMAIL_HOST=imap.example.com\n", encoding="utf-8")
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("assistant:\n  user_name: Alex\n", encoding="utf-8")

    payload = load_settings_payload(env_path=env_file, user_config_path=cfg_file)
    assert payload["config"]["assistant.user_name"] == "Alex"
    assert payload["env"]["EMAIL_HOST"] == "imap.example.com"
    assert payload["secrets"]["GROQ_API_KEY"]["is_set"] is True
    assert payload["secrets"]["GROQ_API_KEY"]["hint"] == "...1234"
    # Raw secret must never appear anywhere in the serialized payload
    assert "gsk_supersecret_1234" not in str(payload)


def test_save_settings_updates_config_and_env_preserving_keys(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nGROQ_API_KEY=old_key_9999\nOTHER_VAR=keepme\n", encoding="utf-8")
    cfg_file = tmp_path / "config.yaml"

    update = SettingsUpdate(
        config={"assistant.user_name": "Sam", "wake_word.enabled": True},
        env={"EMAIL_HOST": "imap.fastmail.com", "GEMINI_API_KEY": "AIza_new_5678", "GROQ_API_KEY": ""},
    )
    res = save_settings_payload(update, env_path=env_file, user_config_path=cfg_file)

    assert res["config"]["assistant.user_name"] == "Sam"
    assert res["config"]["wake_word.enabled"] is True
    assert res["secrets"]["GROQ_API_KEY"]["hint"] == "...9999"
    assert res["secrets"]["GEMINI_API_KEY"]["hint"] == "...5678"

    env_text = env_file.read_text(encoding="utf-8")
    assert "OTHER_VAR=keepme" in env_text
    assert "GROQ_API_KEY=old_key_9999" in env_text
    assert "EMAIL_HOST=imap.fastmail.com" in env_text
    assert "GEMINI_API_KEY=AIza_new_5678" in env_text
    if sys.platform != "win32":   # Windows has no POSIX permission bits
        assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_remote_settings_endpoints_auth_and_idempotency(monkeypatch, tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from aiohttp import web
    from app.remote.server import RemoteServer

    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    cfg_file = tmp_path / "config.yaml"

    import app.core.settings_store as ss
    monkeypatch.setattr(ss, "ENV_PATH", env_file)
    monkeypatch.setattr(ss.cfg_mod, "USER_CONFIG", cfg_file)

    srv = RemoteServer(lambda _t, _c: None, lambda: False)
    srv._token = "test-token-123"

    app = web.Application()
    app.router.add_get("/settings", srv._settings_page)
    app.router.add_get("/api/settings", srv._settings_get)
    app.router.add_post("/api/settings", srv._settings_post)

    async with TestClient(TestServer(app)) as client:
        r_unauth = await client.get("/api/settings")
        assert r_unauth.status == 401

        r_page = await client.get("/settings")
        assert r_page.status == 200

        headers = {"Authorization": "Bearer test-token-123", "Idempotency-Key": "uuid-1"}
        r_post = await client.post("/api/settings", json={"config": {"assistant.user_name": "Jordan"}}, headers=headers)
        assert r_post.status == 200
        body = await r_post.json()
        assert body["config"]["assistant.user_name"] == "Jordan"

        # Same key, different payload -> 422
        r_conflict = await client.post("/api/settings", json={"config": {"assistant.user_name": "Other"}}, headers=headers)
        assert r_conflict.status == 422
