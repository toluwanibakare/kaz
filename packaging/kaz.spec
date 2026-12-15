# PyInstaller spec for the Windows build. Run through scripts/build_windows.ps1.
#
# Output: dist/KAZ AI/ with KAZ.exe (windowed) and kaz-ai.exe (console) sharing one _internal folder. Data files keep
# their source layout inside _internal, so the code's Path(__file__)-relative lookups (config/, assets/, the web
# pages, ui/ for the Electron HUD) work unchanged.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent
ICON = str(ROOT / "app" / "desktop" / "assets" / "kaz.ico")
ELECTRON = ROOT / "ui" / "node_modules" / "electron" / "dist"


def tree(src: Path, dest: str, skip=lambda p: False):
    return [(str(p), str(Path(dest) / p.parent.relative_to(src))) for p in src.rglob("*") if p.is_file() and not skip(p)]


VOICES = ROOT / "assets" / "voices"   # the default Piper voice, put there by scripts/build_windows.ps1
if not list(VOICES.glob("*.onnx.json")):
    raise SystemExit("assets/voices is empty: build with scripts/build_windows.ps1, which fetches the default voice")

datas = [
    (str(ROOT / "config" / "config.yaml"), "config"),
    *tree(VOICES, "assets/voices"),
    (str(ROOT / "config" / "applications.yaml"), "config"),
    (str(ROOT / "assets" / "silero_vad.onnx"), "assets"),
    *tree(ROOT / "app" / "remote" / "web", "app/remote/web"),
    *tree(ROOT / "app" / "setup" / "web", "app/setup/web"),
    *tree(ROOT / "app" / "desktop" / "assets", "app/desktop/assets"),
    *[(str(ROOT / "ui" / f), "ui") for f in ("main.js", "preload.js", "package.json")],
    *tree(ROOT / "ui" / "renderer", "ui/renderer"),
    (str(ROOT / "ui" / "node_modules" / "@iconify-json" / "solar" / "icons.json"), "ui/node_modules/@iconify-json/solar"),
    # The Electron runtime as is (copied, not analysed); only the English locale is kept.
    *tree(ELECTRON, "ui/node_modules/electron/dist",
          skip=lambda p: p.parent.name == "locales" and p.name != "en-US.pak" or p.name == "LICENSES.chromium.html"),
    (str(ELECTRON / "LICENSES.chromium.html"), "licenses"),
]
binaries = []
hiddenimports = collect_submodules("app") + ["win32timezone"]
# Packages with data files or DLLs of their own. `piper` is only an alias for `piper_tts`, which holds espeak-ng-data:
# without it espeak falls back to a build-machine path and ends the whole process on the first spoken reply.
for pkg in ("faster_whisper", "piper", "piper_tts", "ctranslate2", "pyaudiowpatch"):
    d, b, h = collect_all(pkg)
    datas, binaries, hiddenimports = datas + d, binaries + b, hiddenimports + h

a = Analysis(
    [str(ROOT / "packaging" / "kaz_gui.py"), str(ROOT / "packaging" / "kaz_cli.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "torch", "whisper", "gi", "evdev", "pytest", "PyInstaller", "IPython", "matplotlib"],
    noarchive=False,
)
# Some wheels bring an old Visual C++ runtime (msvcp140 14.29). onnxruntime is built with a newer one and crashes
# inside std::mutex with the old copy, so the runtime DLLs are replaced by this machine's current ones (Microsoft
# redistributable files, shipped next to the program).
SYSTEM32 = Path(os.environ["SystemRoot"]) / "System32"
VC_RUNTIME = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll"}
a.binaries = [b for b in a.binaries if b[0].lower() not in VC_RUNTIME] + \
    [(n, str(SYSTEM32 / n), "BINARY") for n in sorted(VC_RUNTIME) if (SYSTEM32 / n).exists()]
pyz = PYZ(a.pure)


def program(script: str, name: str, console: bool):
    scripts = [s for s in a.scripts if s[0] not in ({"kaz_gui", "kaz_cli"} - {script})]
    return EXE(pyz, scripts, exclude_binaries=True, name=name, console=console, icon=ICON, upx=False)


coll = COLLECT(program("kaz_gui", "KAZ", False), program("kaz_cli", "kaz-ai", True), a.binaries, a.datas,
               name="KAZ AI", upx=False)
