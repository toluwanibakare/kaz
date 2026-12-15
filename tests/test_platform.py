"""Tests for platform abstraction and configurable user identity."""
from __future__ import annotations

from app.core.config import Config
from app.platform import (
    PlatformAdapter,
    PlatformInfo,
    detect_platform,
    get_platform_adapter,
    register_platform_adapter,
)


def test_detect_platform_returns_info():
    info = detect_platform()
    assert info.os_name in ("linux", "darwin", "windows") or bool(info.os_name)
    assert isinstance(info.arch, str)


def test_get_platform_adapter_returns_adapter():
    adapter = get_platform_adapter(refresh=True)
    assert isinstance(adapter, PlatformAdapter)
    summary = adapter.status_summary()
    assert "adapter" in summary
    assert "platform" in summary
    assert "capabilities" in summary


def test_custom_platform_adapter_registration():
    class CustomMacAdapter(PlatformAdapter):
        name = "custom-macos"

    register_platform_adapter("darwin:aqua", CustomMacAdapter)
    info = PlatformInfo(
        os_name="darwin",
        distro="macos",
        display_server="quartz",
        desktop_env="aqua",
        arch="arm64",
    )
    from app.platform import _select_adapter

    selected = _select_adapter(info)
    assert selected.name == "custom-macos"


def test_config_user_name_and_creator(monkeypatch):
    monkeypatch.delenv("KAZ_USER_NAME", raising=False)   # a local .env may set it
    cfg = Config({"assistant": {"name": "KAZ AI", "creator": "TMB", "user_name": "Alex"}})
    assert cfg.user_name == "Alex"
    assert cfg.creator_name == "TMB"

    monkeypatch.setenv("KAZ_USER_NAME", "Sam")
    cfg_env = Config({"assistant": {"name": "KAZ AI"}})
    assert cfg_env.user_name == "Sam"
