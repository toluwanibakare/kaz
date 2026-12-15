"""Settings store for KAZ AI: reads/writes ~/.config/kaz-ai/config.yaml and .env safely."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional
import yaml
from pydantic import BaseModel, Field

from app.core import config as cfg_mod

ENV_PATH = cfg_mod.PROJECT_ROOT / ".env"

SECRET_ENV_KEYS: List[str] = [
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "SPOTIFY_CLIENT_ID",
    "SPOTIFY_CLIENT_SECRET",
    "EMAIL_PASSWORD",
    "CALENDAR_ICS_PASSWORD",
]

PLAIN_ENV_KEYS: List[str] = [
    "EMAIL_HOST",
    "EMAIL_PORT",
    "EMAIL_SMTP_HOST",
    "EMAIL_SMTP_PORT",
    "EMAIL_USER",
    "CALENDAR_ICS_URL",
    "CALENDAR_ICS_USER",
]


class SettingsUpdate(BaseModel):
    config: Dict[str, Any] = Field(default_factory=dict)
    env: Dict[str, Optional[str]] = Field(default_factory=dict)
    clear_secrets: List[str] = Field(default_factory=list)


def _read_env_file(path: Path = ENV_PATH) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _write_env_file(updates: Dict[str, Optional[str]], clear_keys: List[str], path: Path = ENV_PATH) -> None:
    existing_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines() if path.exists() else []
    allowed = set(SECRET_ENV_KEYS + PLAIN_ENV_KEYS + ["KAZ_USER_NAME", "OLLAMA_HOST"])

    pending: Dict[str, str] = {}
    for k, v in updates.items():
        if k not in allowed or v is None:
            continue
        val = str(v).strip()
        # Secrets are only overwritten when a non-empty new value is supplied.
        if k in SECRET_ENV_KEYS and not val:
            continue
        pending[k] = val

    to_clear = {k for k in clear_keys if k in allowed}

    new_lines: List[str] = []
    seen = set()
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in to_clear:
                seen.add(key)
                continue
            if key in pending:
                new_lines.append(f"{key}={pending[key]}")
                seen.add(key)
                continue
        new_lines.append(line)

    for k, v in pending.items():
        if k not in seen and k not in to_clear:
            new_lines.append(f"{k}={v}")

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(new_lines).rstrip() + "\n")
    os.chmod(path, 0o600)

    for k in to_clear:
        os.environ.pop(k, None)
    for k, v in pending.items():
        os.environ[k] = v


def _set_nested(target: Dict[str, Any], dotted_key: str, value: Any) -> None:
    parts = dotted_key.split(".")
    cur = target
    for p in parts[:-1]:
        if p not in cur or not isinstance(cur[p], dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value


ALLOWED_CONFIG_KEYS = {
    "assistant.user_name",
    "location.city",
    "location.country",
    "hotkey.key",
    "browser.default",
    "typing.speak_replies",
    "notifications.desktop_toasts",
    "privacy.cloud_ai",
    "privacy.store_conversations",
    "privacy.store_screenshots",
    "ai.vision_provider",
    "ai.gemini_grounding",
    "ai.host",
    "speech.stt.provider",
    "speech.stt.model",
    "speech.tts.voice",
    "speech.tts.speed",
    "wake_word.enabled",
    "wake_word.model_name",
    "wake_word.threshold",
    "wake_word.cooldown_seconds",
    "copilot.enabled",
    "copilot.chunk_seconds",
    "copilot.code_language",
    "copilot.followup_context",
    "copilot.screen_assist",
    "copilot.audio_source",
    "copilot.cv_path",
    "copilot.hide_hotkey",
    "monitor.enabled",
    "monitor.posture_minutes",
    "monitor.idle_suspend_minutes",
    "briefing.push",
    "briefing.time",
    "proactive.eod_time",
    "remote.enabled",
    "remote.port",
}


def load_settings_payload(env_path: Path = ENV_PATH, user_config_path: Path | None = None) -> Dict[str, Any]:
    """Return effective config values plus masked/boolean status for .env secrets."""
    cfg = cfg_mod.Config.load() if user_config_path is None else cfg_mod.Config(
        cfg_mod._deep_merge(cfg_mod._load_yaml(cfg_mod.DEFAULT_CONFIG), cfg_mod._load_yaml(user_config_path))
    )
    env_vals = _read_env_file(env_path)

    config_out: Dict[str, Any] = {}
    for k in sorted(ALLOWED_CONFIG_KEYS):
        config_out[k] = cfg.get(k)

    plain_env: Dict[str, str] = {}
    for k in PLAIN_ENV_KEYS:
        plain_env[k] = env_vals.get(k, os.getenv(k, ""))

    secret_status: Dict[str, Dict[str, Any]] = {}
    for k in SECRET_ENV_KEYS:
        val = env_vals.get(k, os.getenv(k, ""))
        secret_status[k] = {
            "is_set": bool(val),
            "hint": f"...{val[-4:]}" if len(val) >= 4 else ("set" if val else ""),
        }

    return {
        "config": config_out,
        "env": plain_env,
        "secrets": secret_status,
        "paths": {
            "user_config": str(user_config_path or cfg_mod.USER_CONFIG),
            "env_file": str(env_path),
        },
    }


def save_settings_payload(
    update: SettingsUpdate,
    env_path: Path = ENV_PATH,
    user_config_path: Path | None = None,
) -> Dict[str, Any]:
    """Persist allowed config overrides to user_config_path and secrets/env to env_path."""
    target_cfg_path = user_config_path or cfg_mod.USER_CONFIG
    existing_user = cfg_mod._load_yaml(target_cfg_path)

    for k, v in update.config.items():
        if k in ALLOWED_CONFIG_KEYS:
            _set_nested(existing_user, k, v)

    target_cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with open(target_cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(existing_user, f, sort_keys=False)

    if update.env or update.clear_secrets:
        _write_env_file(update.env, update.clear_secrets, path=env_path)

    # Reset cached singleton so subsequent reads pick up updated settings.
    cfg_mod._config = None
    return load_settings_payload(env_path=env_path, user_config_path=target_cfg_path)
