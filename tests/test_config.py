import sys

from app.core.config import get_config

def test_config_loads():
    cfg = get_config()
    assert cfg.assistant_name == "KAZ AI"
    assert cfg.hotkey == ("Win+Alt+Space" if sys.platform == "win32" else "Super+Space")
    assert "ollama" in cfg.ai_host or "localhost" in cfg.ai_host or "127.0.0.1" in cfg.ai_host

def test_model_config():
    cfg = get_config()
    action = cfg.model_config("action")
    assert "name" in action
    assert action["name"] in ("gemma3:4b", "qwen2.5:1.5b", "functiongemma")

def test_applications_loaded():
    cfg = get_config()
    apps = cfg.get("applications")
    assert apps is not None
    assert "chrome" in apps
