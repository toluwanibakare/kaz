# KAZ AI

**An open-source, local-first desktop AI assistant built by TMB.**

> Press `Super + Space`, speak or type, and KAZ controls your desktop, reads your screen, searches the web, manages your calendar and tasks, controls music, and talks back in natural voice.

Currently built and tested for **Fedora Linux (GNOME + Wayland)**, with a modular platform layer (`app/platform/`) so anyone can port and extend KAZ for other Linux distributions, desktop environments, macOS, Windows, or edge devices.

**Windows 10/11** is supported too, with a setup window, tray icon and installer. The Windows port was contributed by Olanrewaju Olamide ([@olamzyweb](https://github.com/olamzyweb)); see [docs/WINDOWS_PORT.md](docs/WINDOWS_PORT.md).

---

## What KAZ Can Do

- **Voice & Natural Conversation**: Global `Super+Space` hotkey, Silero VAD voice activity detection, `faster-whisper` or Groq-hosted Whisper STT, Piper TTS with automatic music ducking, follow-up conversation mode, and persistent memory in SQLite.
- **Hold-to-Ask & Selection AI**: Highlight any text anywhere on screen and press `Super+Shift+E` (or hold `Right Ctrl` while selecting) to ask KAZ about it.
- **Desktop & System Control**: Open and close applications, manage windows (minimize, maximize, restore, close), read/write the clipboard, take Wayland-safe screenshots (XDG Portal), switch dark/light mode, control volume and MPRIS media, lock screen, suspend, or hibernate (with confirmation).
- **Screen Vision & OCR**: Capture and understand what is on your screen using multimodal vision (Gemini or local Ollama) and RapidOCR.
- **Web Search & Grounded Answers**: Open URLs, search the web or YouTube, or get spoken factual answers (`web_answer`) with optional Google Search grounding.
- **Productivity & Daily Tools**: Tasks and reminders, timers and alarms, calendar events, daily morning briefing, journal notes, weather, calculator, currency converter, voice dictation (`dictate_and_type`), and meeting recording (`record_meeting`).
- **Inbox Triage** (`app/inbox/`): Each morning KAZ ranks Gmail by what needs an answer and drafts replies in your voice for approval. Drafts only, never sends. Needs a Gmail token; see `app/inbox/INTEGRATION.md` for the one time setup.
- **Deadline Watcher** (`app/watcher/`): A config-driven list of domains, subscriptions, grants, hackathons and exams. The morning briefing flags what is overdue or due soon, and a daily HUD alert fires at the briefing time. Add your real items in `~/.config/kaz-ai/config.yaml`.
- **Meeting Notes** (`app/meetings/`): Say "summarise the meeting" after a recording to transcribe it and extract decisions, action items with owners, and open questions, saved as markdown and stored in memory.
- **Voice Notes to Tasks** (`app/voicenotes/`): Say "take a voice note" or press `Super+N` to record a short note, transcribe it, and create a task, with a due date when one was stated.
- **Clipboard History** (Windows): Ask for text you copied earlier: *"what did I copy earlier"*, *"copy the link I copied before"*, *"paste the email I copied"*, search, clear or pause. Text only, kept on the PC; copies password managers mark private are skipped, and copied text is never sent to a cloud model. See [docs/CLIPBOARD_HISTORY.md](docs/CLIPBOARD_HISTORY.md).
- **Data Guard** (Windows): *"how much data have I used today"*, *"what's using my data"*, *"set my data plan to 10 GB, renews on the 5th"*, *"how much data do I have left"*. Usage per network and per app from Windows' own records, a plan per network, and alerts at 80% and 100% and when one app burns through data on a metered connection. See [docs/DATA_GUARD.md](docs/DATA_GUARD.md).
- **Messaging & Email**: Pre-filled Gmail drafts and email sending (confirmation-gated), plus WhatsApp messaging and call initiation with contact disambiguation and confirmation.
- **Spotify Integration**: Search and play songs, artists, albums, or playlists on Spotify.
- **Electron HUD & System Monitor**: Floating status pill (`ui/`) plus proactive alerts for battery level, charger state, Wi-Fi, USB devices, and posture break reminders.
- **Phone Remote**: Localhost web remote (`kaz-ai remote`) with 6-digit pairing, voice/text commands, and Web Push notifications (works over `tailscale serve`).
- **Interview Copilot** (`app/copilot/`): live answers from computer audio during interviews and coding sessions. Captures the monitor source (never the microphone), transcribes rolling 4s chunks with Groq Whisper, detects questions and coding tasks, and answers in real time with the last Q and A pairs as follow-up context. Screen Assist (Off/Manual/Smart), select-an-area, CV-grounded answers (PDF/DOCX/text, never invents experience), always-on-top and compact view, start/stop shortcuts, and emergency stop. Stealth is best-effort only: GNOME on Wayland has no hide-from-screencast API, so the copilot hides itself with a hotkey (`Super+H`) or automatically while a PipeWire capture session is active. See `config/config.yaml` under `copilot:`.

---

## Interview Copilot

Start or stop Interview Copilot any of three ways:
- **Hotkey**: Press `Super+I` (`Win+I`, runs `kaz-ai copilot-toggle`)
- **Voice or Typed**: Say or type `"start interview copilot"` (or `"stop"`, `"pause"`, `"resume"`, `"interview copilot status"`). Say `"select an area"` to drag a rectangle and get an answer from that part of the screen.
- **Standalone CLI**:

```bash
python -m app.copilot.session status   # capture and transcription status
python -m app.copilot.session start    # listen on the monitor source (Ctrl-C to stop)
python -m app.copilot.session start --mock --max-chunks 3  # smoke run, no keys needed
python scripts/copilot_selftest.py     # mock self-test, asserts an answer lands first in the feed
```

Configure in `config/config.yaml` (`copilot:`) or `~/.config/kaz-ai/config.yaml`: chunk length, code language, follow-up context size, Screen Assist mode, audio source, CV path, hide hotkey. Transcription needs `GROQ_API_KEY` in `.env`; without it the copilot reports "Groq API key required" and transcribes nothing. Live capture needs PipeWire/PulseAudio (`pactl`) and `ffmpeg`, and is unverified outside Fedora.

---

## Requirements

- **OS (current reference target)**: Fedora Linux (tested on Fedora 43, GNOME 49, Wayland)
- **Python**: 3.12 or newer
- **System tools (Fedora)**: `ffmpeg`, `wl-clipboard`, `xdg-desktop-portal`, `xdg-desktop-portal-gnome`, `playerctl`, `pactl`/`wpctl`, `ydotool` (optional, for selection grab)
- **Local AI (optional / offline fallback)**: [Ollama](https://ollama.com/)
- **Electron HUD (optional)**: Node.js + `pnpm`

---

## Setup Guide

### 1. Clone and Install Python Dependencies

```bash
git clone https://github.com/toluwanibakare/kaz.git
cd kaz
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
pip install -e .
```

Install optional speech/vision extras if you want local STT, TTS, and OCR:

```bash
pip install -e ".[stt,tts,vision,remote]"
```

### 2. Install Fedora System Packages & Local Models

```bash
sudo dnf install -y ffmpeg wl-clipboard xdg-desktop-portal xdg-desktop-portal-gnome \
  python3-gobject gtk4 libadwaita playerctl
```

#### Local LLM via Ollama (recommended as offline fallback or for 100% local mode)

```bash
sudo dnf install -y ollama
sudo systemctl enable --now ollama
ollama pull qwen2.5:1.5b
ollama pull gemma3:4b
```

#### Local STT / TTS

- **Whisper (`faster-whisper`)**: downloads the `base.en` model automatically on first run.
- **Piper TTS**: downloads the configured voice (default `en_GB-cori-medium`, already bundled in the Windows build) to `~/.local/share/kaz-ai/voices/` on first run.

### 3. Add Your API Keys (`.env`)

On Windows you can skip `.env`: `kaz-ai setup` opens a setup window that checks each key and stores it in Windows Credential Manager (it opens by itself on the first `kaz-ai start` when no keys are set). See [docs/WINDOWS_PORT.md](docs/WINDOWS_PORT.md#setup-window-and-api-keys).

Copy the example environment file and add your own keys:

```bash
cp .env.example .env
```

Edit `.env` and fill in the providers you want to use (never commit `.env`):

```env
# Optional: what KAZ calls you (default: Boss)
KAZ_USER_NAME=YourName

# Fast routing & Groq Whisper STT (https://console.groq.com/)
GROQ_API_KEY=your_groq_key

# Vision, screen reading, & Search grounding (https://aistudio.google.com/)
GEMINI_API_KEY=your_gemini_key

# General reasoning & open/free models (https://openrouter.ai/)
OPENROUTER_API_KEY=your_openrouter_key

# Optional Spotify Web API (https://developer.spotify.com/dashboard)
SPOTIFY_CLIENT_ID=
SPOTIFY_CLIENT_SECRET=
```

**Want 100% local / no cloud APIs?** Leave the cloud keys blank and set `privacy.cloud_ai: false` and `speech.stt.provider: "local"` in `~/.config/kaz-ai/config.yaml`. KAZ will run purely on Ollama, local Whisper, and Piper.

### 4. Personalize KAZ (`~/.config/kaz-ai/config.yaml`)

Create `~/.config/kaz-ai/config.yaml` to override any defaults from `config/config.yaml` without modifying tracked files:

```yaml
assistant:
  user_name: "Alex"   # KAZ addresses you by this name, while still knowing TMB built it

location:
  city: "London"      # Optional: pin your city/country if IP geolocation is inaccurate
  country: "United Kingdom"

browser:
  default: "google-chrome"
```

### 5. Set Up Global Hotkeys (Wayland)

**Option A - XDG Portal `GlobalShortcuts` (automatic):**
On first `kaz-ai start`, GNOME asks to allow `Super+Space`. Approve it in **Settings -> Privacy -> Global Shortcuts**.

**Option B - GNOME Custom Shortcut (reliable fallback):**
Open **Settings -> Keyboard -> View and Customize Shortcuts -> Custom Shortcuts** and add:

- **Toggle KAZ Voice**: Command `/path/to/kaz/.venv/bin/kaz-ai toggle`, Shortcut `Super+Space`
- **Toggle Interview Copilot**: Command `/path/to/kaz/.venv/bin/kaz-ai copilot-toggle`, Shortcut `Super+I` (`Win+I`, auto-registered on `kaz-ai start`)
- **Voice Note to Task**: Command `/path/to/kaz/.venv/bin/kaz-ai voice-note`, Shortcut `Super+N` (auto-registered on `kaz-ai start`)
- **Ask KAZ About Highlighted Text**: Command `/path/to/kaz/.venv/bin/kaz-ai ask`, Shortcut `Super+Shift+E`
- **Type to KAZ**: Command `/path/to/kaz/.venv/bin/kaz-ai type`, Shortcut `Super+Shift+K` (optional)

### 6. Run Diagnostics and Start KAZ

```bash
kaz-ai doctor
kaz-ai start
```

### 7. Optional: Electron HUD & Systemd Autostart

To run the floating Electron HUD pill:

```bash
cd ui
pnpm install
pnpm start
```

To run KAZ as a background systemd user service:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/kaz-ai.service ~/.config/systemd/user/
# Optional: edit WorkingDirectory/ExecStart in systemd/kaz-ui.service to match your clone path, then copy it too
systemctl --user daemon-reload
systemctl --user enable --now kaz-ai
```

### 8. Optional: Mobile Version (Phone Remote Guide)

KAZ includes a built-in mobile web app (`app/remote/`) that lets you talk to KAZ, send typed commands, control music/volume, view screenshots, wake/sleep KAZ, and receive push notifications from your phone.

It listens on `127.0.0.1:8765` only and uses **Tailscale Serve** for private HTTPS, so it is never exposed to the public internet.

#### A. One-Time Setup

1. Install and start Tailscale on your Linux laptop:
   ```bash
   sudo dnf install -y tailscale
   sudo systemctl enable --now tailscaled
   sudo tailscale up
   ```
2. Install the **Tailscale** app on your iPhone or Android phone and sign in with the same Tailscale account.
3. Expose KAZ on your private tailnet over HTTPS (run once):
   ```bash
   sudo tailscale serve --bg --https=443 localhost:8765
   ```
4. Make sure KAZ is running (`kaz-ai start` or `systemctl --user enable --now kaz-ai`).

#### B. Pair Your Phone

1. On your laptop, run:
   ```bash
   kaz-ai remote
   ```
   This prints your private pairing URL (`https://<your-laptop>.ts.net/#t=...`) and a QR code (if `qrencode` is installed). Do not share this link; it contains your private pairing token.
2. Open that URL on your phone's browser (Safari on iOS, Chrome on Android).
3. **(Recommended) Add to Home Screen**:
   - **iPhone (Safari)**: Tap **Share -> Add to Home Screen**, then open the **KAZ** icon from your home screen.
   - **Android (Chrome)**: Tap **Menu -> Add to Home Screen / Install App**.
4. When you open the installed home-screen app for the first time, it will ask for a **6-digit pairing code**:
   - Run `kaz-ai remote --code` on your laptop (valid for 5 minutes, single-use) and enter the 6-digit code on your phone.

#### C. How to Use the Mobile App

- **Voice Commands**: Tap the large **Mic** button, speak your request, and tap to send. KAZ transcribes your audio, runs the command on your laptop, and replies in KAZ's Piper voice.
- **Typed Commands & Quick Chips**: Tap the keyboard icon to type commands (or tap any quick chip such as *Daily briefing*, *Read unread emails*, *List my follow-ups*, *End of day wrap-up*, or *Start interview copilot*). Use the **Speaker** button in the top bar to toggle whether typed replies are also spoken aloud on your phone.
- **Full PA Tools on Mobile**: Everything KAZ can do on your laptop works from your phone too, including unread email triage, calendar sync, contact/follow-up tracking, starting/stopping Interview Copilot, and chained multi-step commands (`"and then"`).
- **Music & Volume Control**: When music is playing on your laptop, the music bar appears with **Previous**, **Play/Pause**, **Next**, and a **Volume** slider.
- **Screenshots**: Asking KAZ to take a screenshot attaches a thumbnail in the mobile chat so you can inspect your laptop screen from your phone. Tap it for the full image, then **Share** (the phone's share sheet: Save Image, WhatsApp and so on) or **Save** (downloads the PNG).
- **Notifications**: Tap the **Bell** icon in the top bar to enable Web Push alerts (such as morning briefings configured under `briefing.time` in `config/config.yaml` and system alerts).
- **Sleep / Wake**: Tap the **Power** button in the top bar to put KAZ into standby or wake it remotely.

---

## How to Use KAZ

### CLI Commands

| Command | Description |
|---------|-------------|
| `kaz-ai doctor` | Check Python, platform adapter, Ollama, mic, portal, hotkey, DB, and browser |
| `kaz-ai start` | Start KAZ in interactive REPL + voice mode (`--daemon` for background service) |
| `kaz-ai stop` / `status` | Stop or inspect a running KAZ daemon |
| `kaz-ai toggle` | Trigger a voice listen/respond cycle (bind to `Super+Space`) |
| `kaz-ai voice-note` | Record a voice note and create a task (bind to `Super+N`) |
| `kaz-ai ask` | Grab highlighted text and ask KAZ about it |
| `kaz-ai type` | Open typed input prompt to KAZ |
| `kaz-ai hide` | Toggle HUD privacy visibility |
| `kaz-ai remote [--code]` | Manage phone remote pairing |
| `kaz-ai test-microphone` | Record a short microphone test |
| `kaz-ai test-model` | Test AI model connectivity |
| `kaz-ai test-hotkey` | Test global shortcut registration |
| `kaz-ai config --show` | Print the merged effective configuration |

### Example Prompts & Commands

- *"Who built you?"* or *"Who are you?"*
- *"Open Brave"* / *"Close Spotify"*
- *"Play Starboy on Spotify"* / *"Pause music"* / *"Set volume to 40%"*
- *"What is on my screen?"* / *"Take a screenshot"*
- *"Remind me to push the release at 5 PM"*
- *"Take a voice note"* / *"Summarise the meeting"* / *"Triage my inbox"*
- *"What's on my calendar today?"*
- *"What is the weather today?"*
- *"Convert 100 USD to EUR"*
- *"What did I copy earlier?"* / *"Copy the link I copied before"* (Windows)
- *"Remember that I prefer dark mode and concise answers"*
- *"Shut down KAZ"* (enters standby until you press `Super+Space`)

---

## Architecture & Porting to Any Device

```
kaz/
├── app/
│   ├── main.py              CLI, daemon, voice/text command loop, tool registration
│   ├── platform/            OS/device abstraction (PlatformAdapter, detect_platform)
│   ├── core/                Config, logging, permissions, location, events
│   ├── ai/                  Model router (Groq, Gemini, OpenRouter, Ollama), persona, prompts
│   ├── audio/               Microphone, Silero VAD, faster-whisper STT, Piper TTS, ducking
│   ├── desktop/             Wayland/GNOME integrations (portal screenshots, hotkeys, clipboard, monitor)
│   ├── browser/             Browser control & web search
│   ├── tools/               20+ ToolRegistry modules with permission levels
│   ├── agents/              Planner, executor, and research agents
│   ├── memory/              SQLite storage (conversations, tasks, calendar, journal)
│   ├── remote/              Phone remote web server and Web Push
│   └── ui/                  HUD bridge, tray, overlay
├── config/                  Default config.yaml and applications.yaml
├── systemd/                 User service units
├── ui/                      Electron HUD pill
└── tests/                   Unit and integration tests
```

KAZ is designed so contributors can add support for **other Linux distros (Ubuntu, Arch, KDE, Sway, Hyprland, X11), macOS, or ARM/Raspberry Pi devices** without rewriting core AI or tool logic; the Windows port (`app/platform/windows.py`) is a worked example. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to implement and register a new `PlatformAdapter` in `app/platform/`.

---

## Safety & Privacy

- **No raw shell execution by the LLM**: Every tool call goes through `ToolRegistry.call()` and `permission_for()` (`SAFE`, `CONFIRMATION_REQUIRED`, or `BLOCKED`).
- **Local-first defaults**: Conversations, tasks, calendar, and journal stay in local SQLite (`~/.local/share/kaz-ai/kaz-ai.db`; `%LOCALAPPDATA%\KAZ AI\kaz-ai.db` on Windows). Cloud providers are only used when their API keys are present in `.env` and `privacy.cloud_ai` is enabled.

---

## Testing

```bash
pytest tests/ -v
```

---

## License

MIT License - see [LICENSE](LICENSE).

Built with care by **TMB** and open-sourced for the community.
