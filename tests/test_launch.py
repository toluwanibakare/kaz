"""How KAZ starts itself: `python -m ...` from source, KAZ.exe in the Windows build."""
import sys

from app.core import launch


def test_commands_from_source(monkeypatch):
    monkeypatch.setattr(launch, "FROZEN", False)
    monkeypatch.setattr(sys, "executable", r"C:\venv\python.exe")
    assert launch.kaz_command("start", "--daemon") == [r"C:\venv\python.exe", "-m", "app.main", "start", "--daemon"]
    assert launch.module_command("piper", "-m", "x") == [r"C:\venv\python.exe", "-m", "piper", "-m", "x"]


def test_commands_in_the_build_always_use_the_windowed_exe(monkeypatch):
    """Even when started from the console kaz-ai.exe, children run through KAZ.exe so no console window flashes."""
    monkeypatch.setattr(launch, "FROZEN", True)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\KAZ AI\kaz-ai.exe")
    exe = r"C:\Program Files\KAZ AI\KAZ.exe"
    assert launch.kaz_command("pair") == [exe, "pair"]
    assert launch.module_command("app.desktop.ocr_helper", "shot.png") == [exe, "--module", "app.desktop.ocr_helper", "shot.png"]


def test_main_runs_a_module(monkeypatch, tmp_path):
    (tmp_path / "kaz_probe_mod.py").write_text(
        "import sys, pathlib\nif __name__ == '__main__':\n    pathlib.Path(sys.argv[1]).write_text(repr(sys.argv))\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    out = tmp_path / "argv.txt"
    monkeypatch.setattr(sys, "argv", ["KAZ.exe", "--module", "kaz_probe_mod", str(out), "two"])
    import app.main as main_mod
    main_mod.main()
    assert out.read_text() == repr([str(tmp_path / "kaz_probe_mod.py"), str(out), "two"])
