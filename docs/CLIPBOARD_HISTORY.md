# Clipboard History

KAZ remembers the text you copy so you can ask for it back: "what did I copy earlier", "copy the link I copied
before", "paste the email I copied". It is built on top of the Windows port (see [WINDOWS_PORT.md](WINDOWS_PORT.md))
and currently records on Windows only.

Contributed by Olanrewaju Olamide, alongside the Windows port.

## Using it

Say it after the hotkey, type it in the HUD, or send it from the phone remote.

| Say or type | What happens |
|-------------|--------------|
| "What did I copy earlier?" / "Show my clipboard history" | Lists your recent copies, newest first and numbered. The latest 10 are shown on the HUD card. |
| "Search my clipboard for invoice" / "Find Acme in my clipboard history" | Lists the copies containing that text, with their numbers. |
| "Copy the third one from my clipboard history" / "Copy number 4 from my clipboard history" | Puts that item back on the clipboard, ready for Ctrl+V. Item 1 is the latest copy. |
| "Copy the link I copied before" / "Copy the email I copied" | Puts back the newest copy that contains a link or an email address. |
| "Copy what I copied before" | Puts back item 2, the copy before the current one. |
| "Paste the email I copied" | Same as copy, then presses Ctrl+V in the app you are working in. |
| "Clear my clipboard history" | Deletes every stored item. |
| "Pause clipboard history" / "Resume clipboard history" | Stops and restarts recording. A pause lasts until you resume or KAZ restarts. |

Plain "what's on my clipboard" still reads the current clipboard (the existing `get_clipboard` tool), not the
history.

## Privacy

Clipboards hold passwords, codes and private messages, so the feature is built around what it does not keep or share.

- **Private copies are skipped without being read.** Password managers and Windows mark secrets with clipboard
  formats meant to keep them out of history tools. If any of these is present, the text is never read:
  `ExcludeClipboardContentFromMonitorProcessing`, `Clipboard Viewer Ignore`, or `CanIncludeInClipboardHistory` set
  to 0. These are the same signals Windows' own clipboard history (Win+V) honours.
- **Copied text never goes to a cloud model.** Clipboard requests are matched in `process_user_command` before the
  AI router. Replies put a short summary on their first line ("You have 12 recent copies."). Only that line is
  spoken and kept in the conversation history, which a cloud model can see. The copied text itself appears only
  on screen: the HUD card for voice, and the reply for typed and phone requests.
- **It stays on the PC.** Items live in KAZ's local SQLite database: text only (never images or files), up to 200
  items and 7 days, each capped at 20,000 characters.
- **KAZ's own clipboard changes are not recorded.** That covers copying an item back and the Ctrl+C that
  "Ask KAZ" uses to read highlighted text.

## Configuration

`config/config.yaml`, overridable per PC in the user config:

```yaml
clipboard_history:
  enabled: true     # false: no watcher, and the phrases fall through to the normal assistant
  max_items: 200
  max_days: 7
```

Changes take effect when KAZ restarts (`kaz-ai stop`, then `kaz-ai start --daemon`). Only copies made after KAZ
starts are recorded.

## How it works

| File | Job |
|------|-----|
| `app/desktop/clipboard_watch.py` | Watcher started by the daemon. It polls `GetClipboardSequenceNumber` every 0.5 s, so the clipboard is only opened when something was copied. It checks the private formats, reads `CF_UNICODETEXT`, and retries on the next tick if another app holds the clipboard. |
| `app/memory/clipboard_history.py` | `ClipboardHistory`: SQLite table `clipboard_history (id, text, created_at)`, newest first. It skips blank text and repeats of the latest item, and trims to `max_items` and `max_days` on every insert. |
| `app/tools/clipboard.py` | The `clipboard_history` tool (list, search, copy, paste, clear, pause, resume) and `parse_history_command`, which turns a phrase into tool arguments. |
| `app/desktop/clipboard.py` | `set_clipboard` and `copy_selection_windows` mark KAZ's own changes (`own_change_until`) so the watcher skips them. Also adds `paste_keystroke()` (Ctrl+V). |
| `app/main.py` | Registers the tool, starts the watcher in daemon mode, and adds the fast path in `process_user_command`. The fast path runs before the media shortcut, which would otherwise treat "pause" and "previous" as music commands. |
| `app/skills/registry.py` | Adds the tool to the desktop skill, so requests that miss the fast path still reach it. |

## Limitations

- **Windows only for recording.** On Linux the commands work, but nothing is recorded yet (see below).
- **Copies right after a KAZ write are missed.** KAZ's own writes are skipped for 1.5 s, so a real copy within
  that window is not recorded.
- **The AI route sees results.** A phrase that doesn't match the fast path goes to the AI, which picks the tool
  itself and sees its result. The privacy promise above holds for the matched phrases.
- **Paste needs keyboard focus.** It types into whichever app has focus. After a typed request, the HUD returns
  focus to the previous app first.

## Tests

`tests/test_clipboard_history.py` (26 tests) never touches the real clipboard. It covers:
- storage: ordering, repeats, trimming by count and age, search, the size cap;
- the phrase parser, including phrases it must leave alone ("pause the music", "what's on my clipboard");
- the tool, the watcher loop, and private-format detection with a fake `win32clipboard`;
- routing: the fast path runs before the media shortcut, and no copied text enters the conversation history.

```bash
python -m pytest tests/test_clipboard_history.py
```

Verified live on Windows 10 with a throwaway database: normal copies recorded, a copy marked
`CanIncludeInClipboardHistory` = 0 skipped, a KAZ write skipped.

## Adding Linux support

Only the watcher is Windows-specific. A Linux watcher needs to:
1. Notice clipboard changes, for example with `wl-paste --watch` on Wayland.
2. Skip the `x-kde-passwordManagerHint` MIME type, which password managers set on Linux.
3. Respect `clipboard.own_change_until`.
4. Call `store.add(text)`.

Start it next to `watch_clipboard` in `app/main.py`. The store, tool, parser and fast path need no changes.
