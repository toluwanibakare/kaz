"""Configuration system for KAZ AI.

Loads config/config.yaml + config/applications.yaml + env overrides.
Supports platform-appropriate user config dir:
- Linux/macOS: ~/.config/kaz-ai/
- Windows: %APPDATA%\\KAZ AI\\
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict
import yaml
from dotenv import load_dotenv

load_dotenv()
from app.setup.credentials import load_into_env   # noqa: E402  keys saved by `kaz-ai setup`; env and .env win
load_into_env()

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "config.yaml"
APP_CONFIG = PROJECT_ROOT / "config" / "applications.yaml"


def _app_data_dir() -> Path:
    """Return the platform-appropriate application data directory.

    Linux/macOS: ~/.config/kaz-ai/
    Windows:     %APPDATA%\\KAZ AI\\
    """
    if sys.platform in ("win32", "cygwin"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "KAZ AI"
    return Path.home() / ".config" / "kaz-ai"


def _app_local_dir() -> Path:
    """Return the platform-appropriate local application data directory.

    Linux/macOS: ~/.local/share/kaz-ai/
    Windows:     %LOCALAPPDATA%\\KAZ AI\\
    """
    if sys.platform in ("win32", "cygwin"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "KAZ AI"
    return Path.home() / ".local" / "share" / "kaz-ai"


USER_CONFIG_DIR = _app_data_dir()
USER_CONFIG = USER_CONFIG_DIR / "config.yaml"

LEGACY_DATA_DIR = Path.home() / ".local" / "share" / "kaz-ai"   # where Windows builds kept data before the move


def _resolve_data_dir() -> Path:
    r"""The folder for KAZ's own data (database, logs, voices, tokens). On Windows, data left in the old
    Linux-style folder is moved to %LOCALAPPDATA%\KAZ AI with one folder rename, so it moves whole or not at
    all: while any KAZ is running it holds files open, the rename fails, and the old folder stays in use until a
    later start. Set KAZ_NO_MIGRATE=1 to skip the move (tests do)."""
    new = _app_local_dir()
    if new == LEGACY_DATA_DIR or new.exists() or not LEGACY_DATA_DIR.is_dir():
        return new
    if os.environ.get("KAZ_NO_MIGRATE"):
        return LEGACY_DATA_DIR
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        os.rename(LEGACY_DATA_DIR, new)
        return new
    except OSError:
        return LEGACY_DATA_DIR


DATA_DIR = _resolve_data_dir()

def _load_yaml(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    with open(path, "r") as f:
        return yaml.safe_load(f) or {}

def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result

def _expand_paths(obj: Any) -> Any:
    if isinstance(obj, str) and obj.startswith("~"):
        return os.path.expanduser(obj)
    if isinstance(obj, dict):
        return {k: _expand_paths(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_expand_paths(x) for x in obj]
    return obj

class Config:
    def __init__(self, data: Dict[str, Any]):
        self._data = _expand_paths(data)
        # env overrides
        if os.getenv("OLLAMA_HOST"):
            self._data.setdefault("ai", {})["host"] = os.getenv("OLLAMA_HOST")
        # support both new and legacy env vars
        hotkey_env = os.getenv("KAZ_AI_HOTKEY") or os.getenv("TMB_AI_HOTKEY")
        if hotkey_env:
            self._data.setdefault("hotkey", {})["key"] = hotkey_env
        user_name_env = os.getenv("KAZ_USER_NAME")
        if user_name_env:
            self._data.setdefault("assistant", {})["user_name"] = user_name_env

    @classmethod
    def load(cls) -> "Config":
        data = _load_yaml(DEFAULT_CONFIG)
        apps = _load_yaml(APP_CONFIG)
        if apps:
            # merge applications into main config under 'applications'
            data = _deep_merge(data, apps)
        user = _load_yaml(USER_CONFIG)
        if user:
            data = _deep_merge(data, user)
        return cls(data)

    def get(self, key: str, default: Any = None) -> Any:
        parts = key.split(".")
        cur = self._data
        for p in parts:
            if isinstance(cur, dict) and p in cur:
                cur = cur[p]
            else:
                return default
        return cur

    def all(self) -> Dict[str, Any]:
        return self._data

    def model_config(self, name: str) -> Dict[str, Any]:
        return self.get(f"models.{name}", {})

    @property
    def assistant_name(self) -> str:
        return self.get("assistant.name", "KAZ AI")

    @property
    def user_name(self) -> str:
        return self.get("assistant.user_name", "Boss") or "Boss"

    @property
    def creator_name(self) -> str:
        return self.get("assistant.creator", "TMB") or "TMB"

    @property
    def hotkey(self) -> str:
        key = self.get("hotkey.key", "Super+Space")
        # Windows reserves Win+Space (keyboard layout switch), so RegisterHotKey always fails for it.
        if sys.platform == "win32" and key.replace(" ", "").lower() in ("super+space", "win+space"):
            return "Win+Alt+Space"
        return key

    @property
    def hotkey_spoken(self) -> str:
        """The hotkey as KAZ says it: "Super and Space", "Windows, Alt and Space"."""
        parts = [{"win": "Windows", "super": "Super"}.get(p.strip().lower(), p.strip()) for p in self.hotkey.split("+")]
        return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]

    @property
    def ai_host(self) -> str:
        return self.get("ai.host", "http://127.0.0.1:11434")

    @property
    def db_path(self) -> Path:
        return Path(
            self.get("memory.db_path", str(DATA_DIR / "kaz-ai.db"))
        ).expanduser()

# singleton
_config: Config | None = None

def get_config() -> Config:
    global _config
    if _config is None:
        _config = Config.load()
    return _config
