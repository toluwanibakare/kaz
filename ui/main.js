"use strict";
// KAZ HUD — main process.
// Frameless, transparent, click-through pill pinned to the top centre of the primary display.
// The Python daemon talks to it over a unix socket with newline-delimited JSON:
//   {"type":"state","state":"listening","text":"..."}   state: idle|listening|transcribing|thinking|executing|speaking|dictating|error
//   {"type":"level","v":0.0-1.0}                         live mic/voice level for the waveform
//   {"type":"sound","name":"listen"}                     startup|listen|transcribing|complete|alert
const { app, BrowserWindow, Tray, Menu, screen, ipcMain, nativeImage, clipboard } = require("electron");
const net = require("net");
const fs = require("fs");
const path = require("path");

const DEMO = process.argv.includes("--demo");
const IS_WIN = process.platform === "win32";
// Unix sockets on Linux, named pipes on Windows. Names must match app/core/ipc.py.
const ipcPath = (name) => IS_WIN ? "\\\\.\\pipe\\" + name : path.join(process.env.XDG_RUNTIME_DIR || "/tmp", name + ".sock");
const NOT_RUNNING = "KAZ isn't running. " + (IS_WIN ? "Run kaz-ai start --daemon to start it." : "Press Super+Space to start it.");
const SOCK = process.env.KAZ_UI_SOCK || ipcPath("kaz-ui");
const AI_SOCK_PATH = process.env.KAZ_AI_SOCK || ipcPath("kaz-ai");
const WIN_W = 560;
const WIN_H = 520;   // taller window for copilot feed and settings dropdown
const COMPACT_W = 200;   // compact copilot view: orb only, draggable anywhere
const COMPACT_H = 64;
const TOP_GAP = 6;

const ICON_NAMES = {
  idle: "microphone-3-outline",
  power: "power-bold",
  keyboard: "keyboard-bold",
  listening: "microphone-3-bold",
  transcribing: "soundwave-bold",
  thinking: "brain-bold",
  executing: "bolt-bold",
  speaking: "chat-round-dots-bold",
  dictating: "microphone-3-bold",
  approval: "shield-check-bold",
  notice: "bell-bold",
  timer: "stopwatch-bold",
  alarm: "alarm-bold",
  error: "danger-triangle-bold",
  done: "check-circle-bold",
  music: "music-notes-bold",
  musicOff: "music-notes-outline",
  pause: "pause-bold",
  play: "play-bold",
  skipNext: "skip-next-bold",
  skipPrev: "skip-previous-bold",
};

let win = null;
let hudHidden = false;
let tray = null;
let server = null;
let copilotCompact = false;    // copilot compact view: orb only
let copilotOnTop = true;       // copilot always-on-top request
let placedOn = null;           // id of the display the pill sits on

function loadIcons() {
  const set = require("@iconify-json/solar/icons.json");
  const w = set.width || 24;
  const h = set.height || 24;
  const out = {};
  for (const [key, name] of Object.entries(ICON_NAMES)) {
    const ic = set.icons[name];
    if (ic) out[key] = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${ic.width || w} ${ic.height || h}" fill="currentColor">${ic.body}</svg>`;
  }
  return out;
}

// Windows: the pill sits on the screen the mouse is on. Linux keeps the primary display (Wayland apps can't read the
// pointer position reliably).
function targetDisplay() {
  return IS_WIN ? screen.getDisplayNearestPoint(screen.getCursorScreenPoint()) : screen.getPrimaryDisplay();
}

function placeWindow() {
  if (!win) return;
  const w = copilotCompact ? COMPACT_W : WIN_W;
  const h = copilotCompact ? COMPACT_H : WIN_H;
  const display = targetDisplay();
  const { workArea, bounds } = display;
  placedOn = display.id;
  const x = Math.round(bounds.x + (bounds.width - w) / 2);
  win.setBounds({ x, y: workArea.y + TOP_GAP, width: w, height: h });
}

// Apply the copilot window state (compact size, always on top) after a
// copilot event, and forward the event to the renderer for the visual side.
function applyCopilotEvent(evt) {
  if (!win || win.isDestroyed()) return;
  if (typeof evt.always_on_top === "boolean") {
    copilotOnTop = evt.always_on_top;
    win.setAlwaysOnTop(copilotOnTop, "screen-saver");
  }
  if (typeof evt.compact === "boolean" && evt.compact !== copilotCompact) {
    copilotCompact = evt.compact;
    try { win.setMovable(copilotCompact); } catch (_) { /* Linux may ignore this */ }
    placeWindow();
  }
  win.webContents.send("event", evt);
}

function createWindow() {
  win = new BrowserWindow({
    width: WIN_W,
    height: WIN_H,
    frame: false,
    transparent: true,
    resizable: false,
    movable: false,
    skipTaskbar: true,
    type: "utility",
    hasShadow: false,
    alwaysOnTop: true,
    show: false,
    backgroundColor: "#00000000",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      autoplayPolicy: "no-user-gesture-required",
    },
  });
  win.setAlwaysOnTop(true, "screen-saver");
  // Linux can't forward hover through a click-through window, so instead the window is "shaped" to the pill:
  // only the pill's area receives mouse events (hover + the shutdown button); everything else clicks through.
  win.setShape([{ x: Math.round(WIN_W / 2 - 30), y: 0, width: 60, height: 40 }]);
  win.loadFile(path.join(__dirname, "renderer", "index.html"));
  win.once("ready-to-show", () => {
    placeWindow();
    win.showInactive();
    // Checked live: calling this BEFORE the window is ever shown silently does nothing on XWayland — the X11
    // "stick to every workspace" property only takes on a window that's already mapped. Must come after show().
    win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
    // Checked live via xprop: the `skipTaskbar`/`type: "utility"` constructor options alone did not actually set
    // _NET_WM_STATE_SKIP_TASKBAR on this XWayland/Mutter combo (window came up as a plain _NET_WM_WINDOW_TYPE_NORMAL,
    // which the dock picks up as a running app) — calling setSkipTaskbar again after the window is mapped does.
    win.setSkipTaskbar(true);
  });
  win.webContents.on("did-finish-load", () => {
    win.webContents.send("icons", loadIcons());
    win.webContents.send("event", { type: "state", state: "idle", text: "" });
    if (DEMO) runDemo();
  });
  screen.on("display-metrics-changed", placeWindow);
  // Follow the mouse to another screen; the compact copilot view stays where it was dragged.
  if (IS_WIN) setInterval(() => { if (!copilotCompact && targetDisplay().id !== placedOn) placeWindow(); }, 700);
}

function applyAlwaysOnTop(on) {
  if (!win || win.isDestroyed()) return;
  if (on) win.setAlwaysOnTop(true, "screen-saver");
  else win.setAlwaysOnTop(false);
}

function emit(evt) {
  if (evt && evt.type === "visibility") {
    // Hotkey-triggered hide/show (e.g. before a screen share or recording): makes the window fully transparent
    // rather than calling hide()/show() — checked live, hide()+show() unmaps and remaps the real X11 window, which
    // GNOME's own accessibility layer treats as a brand new window appearing and announces with a visible
    // '"KAZ HUD" is ready' toast the instant you un-hide it, defeating the entire point. Opacity 0 is invisible to
    // the screen and to any capture exactly the same way, without ever unmapping the window.
    if (!win || win.isDestroyed()) return;
    hudHidden = !evt.show;
    if (evt.show) {
      win.setOpacity(1);
      win.setShape([{ x: Math.round(WIN_W / 2 - 30), y: 0, width: 60, height: 40 }]);
    } else {
      win.setShape([]);   // nothing left clickable/hoverable while invisible
      win.setOpacity(0);
    }
    return;
  }
  if (evt && evt.type === "copilot") {
    // Copilot window requests from app/copilot/overlay.py: always-on-top and
    // compact view, both directions. Handled in the main process (window
    // level and size) and forwarded to the renderer (compact visuals and
    // the Q and A feed).
    applyCopilotEvent(evt);
    return;
  }
  if (win && !win.isDestroyed()) win.webContents.send("event", evt);
}

function startSocket() {
  if (!IS_WIN) { try { fs.unlinkSync(SOCK); } catch (_) { /* not there */ } }
  server = net.createServer((conn) => {
    let buf = "";
    conn.setEncoding("utf8");
    conn.on("data", (chunk) => {
      buf += chunk;
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line) continue;
        try { emit(JSON.parse(line)); } catch (_) { /* ignore malformed line */ }
      }
    });
    conn.on("error", () => {});
  });
  server.on("error", (e) => console.error("HUD socket error:", e.code, e.message));
  server.listen(SOCK, () => { if (!IS_WIN) fs.chmodSync(SOCK, 0o600); });
}

function runDemo() {
  const seq = [
    ["listening", "Listening...", 3500],
    ["transcribing", "Transcribing voice...", 1500],
    ["thinking", "Open Spotify and play Starboy", 2200],
    ["executing", "Playing Starboy on Spotify", 1800],
    ["speaking", "Done, Boss. Starboy is playing.", 3500],
    ["error", "Couldn't reach Spotify", 2500],
    ["idle", "", 2500],
  ];
  let i = 0;
  const step = () => {
    const [state, text, ms] = seq[i % seq.length];
    emit({ type: "state", state, text, preview: true });
    i += 1;
    setTimeout(step, ms);
  };
  setTimeout(step, 1200);
}

function createTray() {
  if (IS_WIN) return;   // Windows: the daemon owns the tray icon (app/desktop/tray_windows.py), so it survives standby
  try {
    tray = new Tray(nativeImage.createEmpty());
    const item = (label, state, text) => ({ label, click: () => emit({ type: "state", state, text, preview: true }) });
    tray.setToolTip("KAZ AI");
    tray.setContextMenu(Menu.buildFromTemplate([
      item("Preview: listening", "listening", "Listening..."),
      item("Preview: thinking", "thinking", "Working on it"),
      item("Preview: speaking", "speaking", "At your service, Boss"),
      item("Preview: error", "error", "Something went wrong"),
      item("Preview: idle", "idle", ""),
      { type: "separator" },
      { label: "Quit KAZ HUD", click: () => app.quit() },
    ]));
  } catch (_) { /* GNOME needs the AppIndicator extension for tray icons; HUD works without it */ }
}

app.whenReady().then(() => {
  if (!app.requestSingleInstanceLock()) return app.quit();
  startSocket();
  createWindow();
  createTray();
});
ipcMain.on("ping", () => {});
ipcMain.on("ui:shape", (_e, r) => {
  // The renderer re-reports its shape ~4x/sec on its own schedule; while hidden that would immediately overwrite
  // the empty shape set below and make the invisible window clickable again. Swallow shape updates until shown.
  if (hudHidden) return;
  if (!win || win.isDestroyed() || !r) return;
  const n = (v, max) => Math.max(0, Math.min(max, Math.round(Number(v) || 0)));
  const rects = (Array.isArray(r) ? r : [r]).slice(0, 4).map((q) => ({
    x: n(q.x, WIN_W), y: n(q.y, WIN_H), width: Math.max(1, n(q.width, WIN_W)), height: Math.max(1, n(q.height, WIN_H)),
  }));
  win.setShape(rects);
});
// Typing needs keyboard focus. The window is focusable (a non-focusable one can never gain focus), but it is shown with
// showInactive() so it never steals focus from your work; focus is only taken when you open the typing box.
ipcMain.on("ui:input-open", () => {
  if (!win || win.isDestroyed()) return;
  win.focus();
  if (process.env.KAZ_UI_DEBUG) setTimeout(() => console.log("DEBUG focused:", win.isFocused()), 500);
});
ipcMain.on("ui:input-close", () => {
  if (!win || win.isDestroyed()) return;
  win.blur();
});
// "Ask KAZ" on highlighted text -> daemon: {mode: explain|search|summarize|ask, text, question?}
ipcMain.on("ui:media", (_e, action) => {
  if (!["play", "pause", "next", "previous"].includes(action)) return;
  const c = net.createConnection(AI_SOCK_PATH, () => c.end("media " + action + "\n"));
  c.on("error", () => {});
});
ipcMain.on("ui:ask", (_e, payload) => {
  const AI_SOCK = AI_SOCK_PATH;
  const p = payload || {};
  const line = JSON.stringify({ mode: String(p.mode || "explain"), text: String(p.text || "").slice(0, 6000), question: String(p.question || "").slice(0, 500) });
  const c = net.createConnection(AI_SOCK, () => c.end("ask " + line + "\n"));
  c.on("error", () => emit({ type: "reply", text: NOT_RUNNING }));
});
// Typed message -> daemon (same brain and tools as voice).
ipcMain.on("ui:text", (_e, text) => {
  const AI_SOCK = AI_SOCK_PATH;
  const msg = String(text || "").replace(/\s+/g, " ").trim().slice(0, 2000);
  if (!msg) return;
  const c = net.createConnection(AI_SOCK, () => c.end("text " + msg + "\n"));
  c.on("error", () => emit({ type: "reply", text: NOT_RUNNING }));
});
ipcMain.on("ui:always-on-top", (_e, on) => applyAlwaysOnTop(!!on));
ipcMain.on("ui:copy", (_e, text) => clipboard.writeText(String(text || "")));
function queryDaemon(cmd) {
  return new Promise((resolve) => {
    let out = "";
    const c = net.createConnection(AI_SOCK_PATH, () => c.end(cmd + "\n"));
    c.on("data", (d) => { out += d.toString(); });
    c.on("end", () => {
      try { resolve(JSON.parse(out.trim() || "{}")); }
      catch (_) { resolve({ error: out.trim() || "Invalid response from KAZ daemon" }); }
    });
    c.on("error", () => resolve({ error: "KAZ daemon is not running" }));
  });
}
ipcMain.handle("ui:settings-load", () => queryDaemon("settings-get"));
ipcMain.handle("ui:settings-save", (_e, payload) => queryDaemon("settings-save " + JSON.stringify(payload || {})));
ipcMain.on("ui:settings", () => emit({ type: "settings", open: true }));
// Hover button -> ask the daemon to go into standby (it also stops this HUD).
ipcMain.on("ui:shutdown", () => {
  const AI_SOCK = AI_SOCK_PATH;
  const c = net.createConnection(AI_SOCK, () => c.end("shutdown\n"));
  c.on("error", () => app.quit()); // daemon not reachable: just close the HUD
  setTimeout(() => app.quit(), 2500);
});
app.on("window-all-closed", () => app.quit());
app.on("will-quit", () => { if (!IS_WIN) { try { fs.unlinkSync(SOCK); } catch (_) {} } });
