# KAZ AI — Windows Port Guide

This document describes how to run and develop KAZ AI on Windows. It is a
companion to `README.md` (which targets Fedora Linux / GNOME / Wayland).

## Status

The platform abstraction layer (`app/platform/`) now includes a `WindowsAdapter`
that implements the `PlatformAdapter` interface using Win32 APIs. The Linux /
Fedora / GNOME / Wayland adapter is unchanged.

Windows port by Olanrewaju Olamide. Built on top of it: [Clipboard History](CLIPBOARD_HISTORY.md) and [Data Guard](DATA_GUARD.md).

## Prerequisites on Windows

Install these before running KAZ AI:

| Tool | Purpose | How to install |
|------|---------|----------------|
| Python 3.12+ | Runtime | https://python.org or winget/chocolatey |
| Ollama | Local LLM backend | https://ollama.com (Windows installer) |
| ffmpeg | Audio/video processing | `winget install ffmpeg` or https://ffmpeg.org |
| Node.js + pnpm | Electron HUD (`ui/`) | https://nodejs.org, then `npm install -g pnpm` |
| Git | Version control | https://git-scm.com or winget |

## Python Dependencies

Core (always installed):

```bash
pip install -r requirements.txt
pip install -e .
```

Optional feature extras (install as needed):

```bash
pip install -e ".[stt,tts,vision,remote,ui,dev]"
```

Windows-specific platform dependencies:

```bash
pip install pywin32 pycaw mss win10toast PyAudioWPatch
```

| Package | Used by |
|---------|---------|
| `pywin32` | Clipboard, active window, media keys, notifications fallback |
| `pycaw` | System volume control via Windows Core Audio |
| `mss` | Screenshots (`take_screenshot`, Interview Copilot Screen Assist) |
| `win10toast` | Windows Toast notifications |
| `PyAudioWPatch` | Computer-audio capture (WASAPI loopback) for meeting recording and the Interview Copilot |

Offline speech recognition: Groq is the primary STT; when it is down or `speech.stt.provider: local`, KAZ falls back
to `faster-whisper` from the `stt` extra (`pip install faster-whisper "av<19"` is enough; `openai-whisper` is not
needed). PyAV 19 removed the `metadata_errors` argument faster-whisper 1.2.1 passes, so every transcription failed
with `open() got an unexpected keyword argument 'metadata_errors'` until `av` was pinned below 19. The first use
downloads the `base.en` model (about 140 MB) into the Hugging Face cache. On the test laptop: about 10 s for the first
command (model load), about 4 s after that.

## Configuration Paths

Both folders follow Windows conventions. Every module takes the data folder from
`DATA_DIR` in `app/core/config.py`; `kaz-ai config --path` prints both folders.

| Item | Linux path | Windows path |
|------|-----------|--------------|
| Config file (and `gmail-token.json`) | `~/.config/kaz-ai/` | `%APPDATA%\KAZ AI\` |
| Database | `~/.local/share/kaz-ai/kaz-ai.db` | `%LOCALAPPDATA%\KAZ AI\kaz-ai.db` |
| Logs (incl. `hud.log`) | `~/.local/share/kaz-ai/logs/` | `%LOCALAPPDATA%\KAZ AI\logs\` |
| Voices, sounds, journals, phone pairing key, push keys, WhatsApp profile | `~/.local/share/kaz-ai/` | `%LOCALAPPDATA%\KAZ AI\` |

**Moving from older Windows builds.** Older builds kept data in
`C:\Users\<you>\.local\share\kaz-ai`. On the first run after updating, KAZ moves
that folder to `%LOCALAPPDATA%\KAZ AI` with a single rename, so it moves whole or
not at all. While any KAZ is running it holds files open, Windows refuses the
rename, and KAZ keeps using the old folder until a later start. If both folders
exist, the new one is used and the old one is left untouched. Set
`KAZ_NO_MIGRATE=1` to skip the move.

Create `config.yaml` at `%APPDATA%\KAZ AI\config.yaml` to override defaults
from `config/config.yaml` without modifying tracked files.

Example minimal `config.yaml`:

```yaml
assistant:
  user_name: "YourName"
location:
  city: "YourCity"
  country: "YourCountry"
privacy:
  cloud_ai: false
speech:
  stt_provider: "local"
  tts_provider: "local"
```

Set `privacy.cloud_ai: false` and leave API keys blank in `.env` for 100%
local mode (Ollama + faster-whisper + Piper).

## Setup window and API keys

Run `kaz-ai setup` to open the setup window: what KAZ calls you, plus your
Groq, Gemini, OpenRouter and Spotify keys. `kaz-ai start` opens it by itself on
the first run, when no key is set anywhere and setup was never finished or
skipped (`%LOCALAPPDATA%\KAZ AI\setup_done` marks that).

- Each key is checked with one read-only call to its own provider before it is
  saved. A key the provider refuses is not saved; a key that can't be checked
  (offline, timeout) is saved and flagged.
- Keys are stored in Windows Credential Manager as generic credentials named
  `KAZ AI/<VARIABLE>` (see them under Control Panel > Credential Manager >
  Windows Credentials). They are never written to a file, and the window only
  ever gets back a hint such as `gsk_...a1b2`.
- At startup KAZ copies saved keys into the environment for any variable not
  already set, so a real environment variable or `.env` still wins.
- Your name is written into `%APPDATA%\KAZ AI\config.yaml`; the rest of that
  file, comments included, is left as it is.
- If KAZ is running when you save, the window offers **Restart KAZ** (keys are
  read once, at start).
- The window is a page served on `127.0.0.1` (random port) that only answers
  requests carrying the one-time token from its URL, opened as an Edge app
  window with its own profile. Closing the window stops it; it also stops after
  30 minutes without use.

Code: `app/setup/` (`credentials.py`, `checks.py`, `user_config.py`,
`server.py`, `web/index.html`).

## Environment Variables (`.env`)

For development, or instead of the setup window: copy `.env.example` to `.env`
in the project root and fill in the keys you want to use. Never commit `.env`.

| Variable | Purpose |
|----------|---------|
| `GROQ_API_KEY` | Fast routing + Whisper STT (cloud) |
| `GEMINI_API_KEY` | Vision, screen reading, search grounding (cloud) |
| `OPENROUTER_API_KEY` | General reasoning models (cloud) |
| `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET` | Spotify integration |
| `OLLAMA_HOST` | Ollama endpoint (default `http://localhost:11434`) |

## Running KAZ AI

```bash
# Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\activate

# Install dependencies
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
pip install -e .
pip install -e ".[stt,tts,vision,remote]"

# Install Ollama models (run separately after installing Ollama)
ollama pull qwen2.5:1.5b
ollama pull gemma3:4b

# Run diagnostics
kaz-ai doctor

# Start KAZ AI
kaz-ai start

CLI commands available:

| Command | Description |
|---------|-------------|
| `kaz-ai doctor` | Check Python, Ollama, mic, speakers, hotkey, DB, config |
| `kaz-ai start` | Start interactive REPL + voice mode (`--daemon` for background) |
| `kaz-ai stop` / `status` | Stop or inspect a running daemon |
| `kaz-ai toggle` | Trigger voice listen/respond cycle (bind to a hotkey) |
| `kaz-ai voice-note` | Record a voice note and create a task |
| `kaz-ai ask` | Grab highlighted text and ask KAZ about it |
| `kaz-ai type` | Open typed input prompt |
| `kaz-ai hide` | Toggle HUD privacy visibility |
| `kaz-ai remote [--code]` | Manage phone remote pairing |
| `kaz-ai pair` | Open the Pair a phone window (Tailscale checks, QR code) |
| `kaz-ai test-microphone` | Record a short microphone test |
| `kaz-ai test-model` | Test AI model connectivity |
| `kaz-ai test-hotkey` | Test global shortcut registration |
| `kaz-ai config --show` | Print merged effective configuration |

## Global Hotkeys on Windows

KAZ AI now includes a native Windows global hotkey listener using
[Win32 `RegisterHotKey`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-registerhotkey)
(`app/desktop/windows_hotkey.py`). No external tools like AutoHotkey are needed.

### Default hotkey

| Hotkey | Action |
|--------|--------|
| `Win + Alt + Space` | Toggle KAZ AI voice listen/respond cycle |

Windows reserves `Win + Space` for switching keyboard layouts, so
`RegisterHotKey` always fails for it (error 1409). When the configured key is
the shared default `Super+Space` (or `Win+Space`), `Config.hotkey` uses
`Win+Alt+Space` on Windows instead.

### How it works

- `WindowsHotkeyManager` creates a message-only window and registers the
  hotkey via `RegisterHotKey`. A background thread runs the Win32 message
  loop (`GetMessage`/`DispatchMessage`).
- `kaz-ai start` (terminal mode) starts the listener too. Each press calls
  `_toggle_session()` through `asyncio.run_coroutine_threadsafe`, using the
  event loop captured on the main thread (`_start_windows_hotkey` in
  `app/main.py`).
- On shutdown, the listener is stopped and the hotkey is unregistered.
- A key with no modifier is refused, so a bad config can never take over the
  bare spacebar.

### Dependencies

The listener requires `pywin32` (already listed as a Windows-specific
dependency):

```bash
pip install pywin32
```

### Testing

```bash
# Verify the listener starts and stops without error
kaz-ai test-hotkey

# Expected output:
# Hotkey Win+Alt+Space: OK - Win32 global hotkey listener verified
```

`test-hotkey` only starts and stops the listener. Whether registration
succeeded is logged by `kaz-ai.hotkey` ("registered via Win32
RegisterHotKey" or "Failed to register hotkey ... err=").

### Binding a different key

Set `KAZ_AI_HOTKEY` in `.env`, or `hotkey.key` in your user `config.yaml`.
Supported modifier names: `win`, `super`, `meta`, `shift`, `ctrl`, `alt`.
Supported key: `space`. Free combinations checked on Windows 10:
`Win+Alt+Space`, `Ctrl+Alt+Space`, `Ctrl+Shift+Space` (the last clashes with
VS Code parameter hints).

```yaml
hotkey:
  key: "Ctrl+Alt+Space"
```

### Limitations

- Only one global hotkey is registered at a time.
- If the hotkey fails with err=1409, another app or Windows owns it: pick a
  different combination.
- `kaz-ai stop` sends `quit` to the daemon over its control pipe (the HUD
  closes with it). A terminal-mode session stops with `exit` or Ctrl+C.

### Hold-to-ask and selected text

Linux reads Right Ctrl through `evdev`. Windows polls `GetAsyncKeyState` for
Right Ctrl and the left mouse button only (no other key is read). Hold Right
Ctrl, drag-select text, release: KAZ presses Ctrl+C in that app, reads the
copy, puts your previous clipboard text back, and opens the Ask panel. It only
fires when the mouse button went down during the hold, so ordinary Right Ctrl
shortcuts never trigger it. Daemon mode only, same as Linux. Non-text
clipboard content (for example an image) is not restored, also same as Linux.

## Local IPC (daemon control and HUD)

Linux uses unix sockets; Windows has no `AF_UNIX` in Python, so it uses named
pipes with the same newline-delimited protocol. Paths come from
`app/core/ipc.py` and `ipcPath()` in `ui/main.js`:

| Channel | Linux | Windows |
|---------|-------|---------|
| CLI / HUD -> daemon (`app/core/control.py`) | `$XDG_RUNTIME_DIR/kaz-ai.sock` | `\\.\pipe\kaz-ai` |
| daemon -> HUD (`app/ui/bridge.py`) | `$XDG_RUNTIME_DIR/kaz-ui.sock` | `\\.\pipe\kaz-ui` |

- Default named-pipe security gives write access only to your user, SYSTEM
  and administrators, so other accounts cannot send commands.
- A pipe has no connect backlog, so clients retry briefly while the server is
  busy (`open_pipe()` in `app/core/ipc.py`). A missing server fails at once.
- `kaz-ai start` (both modes) launches the HUD itself (`app/ui/hud.py`), since
  there is no `kaz-ui.service`. Standby closes it, waking reopens it, and it
  closes when KAZ exits. A HUD you started by hand is reused, not duplicated.
  HUD output goes to `hud.log` next to `kaz-ai.log`. If
  `ui\node_modules\electron\dist\electron.exe` is missing, KAZ logs a warning
  and runs without the HUD: run `npm install` in `ui/` (if the Electron
  download stalls, `node node_modules/electron/install.js` retries it).
- `os.path.exists()` is always False for a named pipe, so "is it listening"
  checks use `ipc_exists()`, which looks the name up in `\\.\pipe\`.

## System Tray / Background Service

### Tray icon

In daemon mode (`kaz-ai start --daemon`) KAZ puts its icon in the notification
area. Windows 10 tucks new icons behind the up-arrow; drag it onto the taskbar
to keep it visible. Right-click (or left-click) for the menu:

- awake: Talk to KAZ, Type to KAZ, Hide/Show the HUD, Put KAZ to sleep
- asleep: Wake KAZ
- always: Settings... (opens `kaz-ai setup`), Open logs folder, Quit KAZ

Double-click talks to KAZ (or wakes it). The tray lives in the daemon
(`app/desktop/tray_windows.py`, pywin32 `Shell_NotifyIcon`), not in the Electron
HUD, because standby stops the HUD and the icon must stay to wake KAZ. Menu
items run the same commands as the hotkeys and the control pipe. The HUD's own
Electron tray is off on Windows. Turn the icon off with `tray: enabled: false`.

### Starting KAZ in the background

Linux uses `systemd --user` units (`kaz-ai.service`, `kaz-ui.service`).
Windows does not have systemd. Options for running KAZ in the background:

### Option A: Windows Task Scheduler (simplest)

1. Open Task Scheduler → Create Task.
2. Trigger: At log on, for your user.
3. Action: Start a program → `python.exe` (or `.venv\python.exe`)
   with arguments `-m app.main start --daemon`
4. Set "Start in" to your KAZ project directory.
5. Check "Run whether user is logged on or not" if you want it headless.

### Option B: NSSM (Non-Sucking Service Manager)

1. Download NSSM from https://nssm.cc.
2. `nssm install KAZAI "C:\path\to\.venv\python.exe" "-m app.main start --daemon"`
3. `nssm set KAZAI AppDirectory "C:\path\to\kaz"`
4. `nssm start KAZAI`

### Option C: Startup shortcut

Place a `.bat` or `.vbs` shortcut in `shell:startup` that launches

## Electron HUD (`ui/`)

The Electron HUD pill is cross-platform. On Windows:

```bash
cd ui
pnpm install
pnpm start
```

You need Node.js and pnpm installed. The HUD communicates with the Python
backend over localhost.

With more than one screen, the pill moves to the top of whichever screen the mouse is on (checked every
0.7 s). The compact Interview Copilot view stays where you drag it. Linux keeps the pill on the primary display.

## Known Limitations on Windows

| Area | Limitation |
|------|------------|
| **Media control** | Sends the Windows media keys. There is one play/pause key, so "play" and "pause" both toggle, and the result is not verified (Linux checks MPRIS state). |
| **Spotify** | Opens the track (or search) URI in the Spotify app. Playback is not confirmed, and the reply says so. |
| **Meeting recording** | Saved as 16 kHz mono WAV parts (`meeting-000.wav`, 10 minutes each, about 115 MB per hour) instead of Opus, because ffmpeg is not assumed on Windows. |
| **USB device alerts** | Linux only (`lsusb`). |
| **Screen capture** | Uses `mss` (full-screen capture). No per-app window capture or Wayland-safe portal equivalent. |
| **GTK UI** | The GTK4/libadwaita overlay is not used on Windows. Electron HUD is the recommended UI. |
| **Tailscale phone remote** | Works on Windows, but you must install Tailscale for Windows separately. See "Phone remote" below. |
| **KAZ's voice latency** | The default is `en_GB-cori-medium` (1.6 s for 8 s of speech on the test machine). `en_GB-cori-high` renders slower than real time on a modest laptop CPU (15.7 s for the same text). Set the voice per PC in `%APPDATA%\KAZ AI\config.yaml` (`speech: tts: voice:`), which overrides `config/config.yaml`. |

### Tool ports

These tools have Windows branches, with no new dependencies:

| Tool | Windows implementation |
|------|------------------------|
| `set_volume` | `WindowsAdapter.set_volume` via pycaw `EndpointVolume` (set, 5% up/down, mute, unmute) |
| `media_control` | `WindowsAdapter.media_control` (media keys) |
| `clipboard_history` | Windows only. `app/desktop/clipboard_watch.py` polls the clipboard sequence number (0.5 s) and stores copied text in SQLite (`app/memory/clipboard_history.py`; 200 items, 7 days, `clipboard_history:` in config). Skips copies marked private (`ExcludeClipboardContentFromMonitorProcessing`, `Clipboard Viewer Ignore`, `CanIncludeInClipboardHistory` = 0, as password managers set), non-text copies and KAZ's own clipboard writes. Voice and typed requests are matched in `process_user_command` so copied text is shown on screen and never sent to a cloud model. See [CLIPBOARD_HISTORY.md](CLIPBOARD_HISTORY.md) |
| `data_usage` | Windows only. `app/desktop/data_usage.py` reads Windows' per-network, per-app data records (WinRT `NetworkInformation` through PowerShell, no admin). Plans per network in SQLite (`app/memory/data_plans.py`), watcher alerts at 80%/100% and on heavy apps (`data_guard:` in config). See [DATA_GUARD.md](DATA_GUARD.md) |
| `lock_screen` | `LockWorkStation` |
| `set_dark_mode` | HKCU `...\Themes\Personalize` (`AppsUseLightTheme`, `SystemUsesLightTheme`) plus an `ImmersiveColorSet` broadcast |
| `system_status` | `GlobalMemoryStatusEx`, `GetTickCount64`, `GetSystemPowerStatus`, `netsh wlan show interfaces` |
| system monitor | battery as above, Windows Network List Manager for online/offline, `GetLastInputInfo` for idle time |
| `open_file` | `os.startfile` |
| sounds, reminder and calendar chimes | `winsound` with KAZ's generated WAV effects |
| desktop toasts | `WindowsAdapter.notify` (win10toast), only when `notifications.desktop_toasts` is true |
| `dictate_and_type` | pastes with Ctrl+V |
| `open_application` / `close_application` | `app/desktop/windows_apps.py`: Start Menu shortcuts (exact, prefix, then whole-word match; maintenance shortcuts such as "reset" or "uninstall" never match), PATH, then App Paths. "files" opens Explorer and "terminal" opens Windows Terminal or PowerShell. Closing asks the app to close (`taskkill` without `/F`) and never targets Explorer. |
| `play_spotify` | `spotify:` URI via `os.startfile` |
| `take_screenshot` | `app/desktop/screenshot_windows.py`: whole screen via mss, saved to `Pictures\Screenshots` and copied to the clipboard as an image; area mode opens Win+Shift+S |
| Spotify now playing and volume | `app/desktop/spotify_windows.py`: track from the Spotify window title ("Artist - Song"), volume from Spotify's own audio session (pycaw). Paused is reported only for the track last seen playing, as on Linux |
| KAZ's voice | Piper renders in-process with the voice kept loaded (a fresh `python -m piper` costs about 5 s per sentence on Windows), and `app/audio/playback_windows.py` plays the WAV on its own sounddevice stream, so chimes cannot cut it off and barge-in still stops it. Needs the `stt` (sounddevice) and `tts` (piper-tts) extras |
| Music ducking | `app/audio/ducking.py` uses `spotify_windows` (playing state from the window title, Spotify's own audio session). It used to report Spotify as always playing and aim at the system master volume |
| Interview Copilot Screen Assist | screenshot via mss (`grab_screen_png()` in `app/platform/windows.py`); JPEG convert and area crop with Pillow when ffmpeg is absent |

### Computer audio (meeting recording and Interview Copilot)

Both need what the computer plays (the other people on a call), which Windows
exposes as the WASAPI loopback of the default output device. PyAudioWPatch
opens it; `app/audio/loopback_windows.py` downmixes to 16 kHz mono with numpy
and writes plain WAV, so ffmpeg is not needed. Loopback sends no frames while
nothing plays, so silence is filled with zeros.

- **Interview Copilot**: `MonitorCapture` records 4-second loopback chunks into
  `%TEMP%\kaz-ai-copilot`.
- **Meeting recording** (`record_meeting`): starts a detached
  `python -m app.audio.loopback_windows record <folder>` process, so a daemon
  restart does not cut the recording (the Linux version uses a systemd unit for
  the same reason). It mixes the microphone (boosted 2.5x, as on Linux) with the
  loopback, using the microphone as the clock, into 10-minute WAV parts that
  stay under Groq's upload limit. "Stop recording" creates a `stop` file in the
  meeting folder; the recorder closes its file and exits (forced after 10 s;
  the WAV headers are rewritten on every write, so the file stays valid).
  Without a microphone it records only the computer audio, and the reply says so.

### Phone remote

The phone web app (`app/remote/`) starts with the daemon (`kaz-ai start --daemon`, not plain `kaz-ai start`, which is terminal mode) on `127.0.0.1:8765`, same as Linux.

Easiest: open **Pair a phone...** from the tray icon (or run `kaz-ai pair`). It checks Tailscale, turns on `tailscale serve` (asking for admin only if needed) and shows a QR code to scan. By hand:

1. Install Tailscale for Windows and sign in; install Tailscale on the phone with the same account.
2. In a terminal opened as administrator: `tailscale serve --bg --https=443 localhost:8765`.
3. `kaz-ai remote` prints the pairing link (it also finds `C:\Program Files\Tailscale\tailscale.exe` when it is not on PATH).

Windows differences: KAZ's spoken reply is sent to the phone as WAV when ffmpeg is missing (larger than the
Linux m4a; needs `piper-tts`); standby replies name the Windows hotkey; the music strip and volume slider follow
the Spotify desktop app as described in the table above.

## Building the Windows program and installer

```powershell
.venv\Scripts\pip install -e .[windows,stt,tts,remote,build]   # PyInstaller is in the build extra
cd ui; npm install; cd ..                                       # the HUD's Electron gets bundled
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -Installer
```

- `dist\KAZ AI\` is the program folder (about 700 MB): `KAZ.exe` (no console) and `kaz-ai.exe` (console, same commands as `kaz-ai`), sharing `_internal\`. Without `-Installer` only this folder is built.
- `dist\KAZ-AI-Setup-<version>.exe` (about 230 MB) is the installer: Inno Setup 6 (`winget install JRSoftware.InnoSetup`), script `packaging\kaz.iss`. It installs for the current user without an admin prompt into `%LOCALAPPDATA%\Programs\KAZ AI`, adds a Start Menu shortcut, optionally starts KAZ at sign-in, and its uninstaller asks before deleting KAZ's data.
- Opening `KAZ.exe` with no arguments starts KAZ in the background with its tray icon, or wakes the KAZ already running. On first run (no keys anywhere) it opens the setup window; the build does not read `.env`.
- KAZ starts its own windows and helpers through `app/core/launch.py`: `python -m ...` from source, `KAZ.exe ...` / `KAZ.exe --module <module>` in the build.
- The windowed `KAZ.exe` writes its console output, native libraries' errors and crash tracebacks to `%LOCALAPPDATA%\KAZ AI\logs\console.log`.
- Spec notes (`packaging\kaz.spec`): data files keep their source layout inside `_internal\`; the Visual C++ runtime DLLs are replaced by the build machine's current ones (an old `msvcp140.dll` from a wheel crashes onnxruntime); `piper_tts` is collected whole (espeak-ng data); only Electron's English locale is kept.
- Not bundled: Ollama, ffmpeg and Tailscale (optional, installed separately). Whisper models and Piper voices download on first use, as from source. The build is not code-signed, so Windows SmartScreen warns on first run.

## Testing

Run the test suite:

```bash
pytest tests/ -v
```

Note: Some tests may fail on Windows if they assume Linux-specific system
tools (e.g. `pactl`, `gdbus`, `notify-send`). These are pre-existing and
not caused by the Windows port.

## Directory Structure (Windows-relevant)

```
kaz/
├── app/
│   ├── platform/
│   │   ├── base.py          # Abstract PlatformAdapter + detect_platform()
│   │   ├── __init__.py      # Adapter registry (includes WindowsAdapter)
│   │   ├── fedora_gnome.py  # Linux/Fedora/GNOME/Wayland adapter
│   │   └── windows.py       # NEW: Windows adapter
│   ├── desktop/             # Linux desktop integrations (not used on Windows)
│   ├── tools/               # Tool registry and implementations (cross-platform)
│   ├── ai/                  # AI providers (cross-platform)
│   ├── audio/               # Audio pipeline (cross-platform Python)
│   ├── memory/              # SQLite memory (cross-platform)
│   └── main.py              # CLI entry point (cross-platform)
├── config/
│   └── config.yaml          # Default config (overridden by %APPDATA% config)
├── ui/                      # Electron HUD (cross-platform)
├── systemd/                 # Linux systemd units (not used on Windows)
├── tests/
├── pyproject.toml
├── requirements.txt
└── README.md
```

## Contributing to the Windows Port

Follow the standing rules in `AGENTS.md`:
- One small verifiable slice at a time
- Keep `HANDOVER.md` current when project state changes
- No em dashes in code, comments, copy, or commits
- Push to `staging`, open PR to `main`, never push `main` directly

If you fix a Windows-specific issue or add a Windows capability, update this
document and `HANDOVER.md` accordingly.

## Troubleshooting

| Problem | Likely cause | Fix |
|---------|-------------|-----|
| `kaz-ai doctor` fails on Ollama | Ollama not running or not installed | Start Ollama, run `ollama serve` or check the Ollama app |
| `ImportError: pywin32` | Missing dependency | `pip install pywin32` |
| `ImportError: pycaw` | Missing dependency | `pip install pycaw` |
| Screenshot returns blank/black | `mss` permissions or monitor index | Try running as a normal user; check display scaling |
| Notifications don't appear | `win10toast` or `pywin32` missing | Install one of them |
| Volume control fails | `pycaw` missing or audio endpoint unavailable | `pip install pycaw`; check speakers are enabled |
| Config not found | Wrong path | Create `%APPDATA%\KAZ AI\config.yaml` |
`kaz-ai start` minimized.