r"""The data folder: %LOCALAPPDATA%\KAZ AI on Windows, moved whole from the old Linux-style folder or not at all."""
import pytest

from app.core import config


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    legacy, new = tmp_path / "home" / ".local" / "share" / "kaz-ai", tmp_path / "Local" / "KAZ AI"
    legacy.mkdir(parents=True)
    (legacy / "kaz-ai.db").write_bytes(b"db")
    (legacy / "voices").mkdir()
    (legacy / "voices" / "v.onnx").write_bytes(b"voice")
    monkeypatch.setattr(config, "LEGACY_DATA_DIR", legacy)
    monkeypatch.setattr(config, "_app_local_dir", lambda: new)
    monkeypatch.delenv("KAZ_NO_MIGRATE", raising=False)
    return legacy, new


def test_old_folder_moves_whole(dirs):
    legacy, new = dirs
    assert config._resolve_data_dir() == new
    assert not legacy.exists() and (new / "kaz-ai.db").read_bytes() == b"db" and (new / "voices" / "v.onnx").exists()
    assert config._resolve_data_dir() == new                  # later starts: nothing left to move


def test_running_kaz_keeps_the_old_folder_until_a_later_start(dirs, monkeypatch):
    legacy, new = dirs

    def locked(src, dst):
        raise PermissionError("in use")
    monkeypatch.setattr(config.os, "rename", locked)
    assert config._resolve_data_dir() == legacy and (legacy / "kaz-ai.db").exists() and not new.exists()


def test_existing_new_folder_wins_and_opt_out_skips_the_move(dirs, monkeypatch):
    legacy, new = dirs
    monkeypatch.setenv("KAZ_NO_MIGRATE", "1")
    assert config._resolve_data_dir() == legacy and legacy.exists()
    new.mkdir(parents=True)
    assert config._resolve_data_dir() == new and legacy.exists()   # never merged or overwritten


def test_linux_folder_is_unchanged(dirs, monkeypatch):
    legacy, _ = dirs
    monkeypatch.setattr(config, "_app_local_dir", lambda: legacy)
    assert config._resolve_data_dir() == legacy and legacy.exists()


def test_paths_follow_the_data_folder():
    from app.audio import sounds
    from app.remote import push, server
    from app.tools import meeting
    for path in (server.TOKEN_FILE, push.DIR, sounds.SOUNDS_DIR, meeting.STATE_FILE):
        assert config.DATA_DIR in (path, *path.parents)
    assert config.get_config().db_path.parent == config.DATA_DIR
