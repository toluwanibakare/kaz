"use strict";
// KAZ HUD renderer: state machine + canvas effects (ring around the orb, waveform).
const COLORS = {
  idle: "#7c7c8c",
  listening: "#38bdf8",
  dictating: "#38bdf8",
  transcribing: "#e0e7ff",
  thinking: "#a78bfa",
  executing: "#fbbf24",
  speaking: "#34d399",
  approval: "#fbbf24",
  notice: "#67e8f9",
  error: "#f87171",
};
const LABELS = {
  idle: "KAZ",
  listening: "Listening",
  dictating: "Dictating",
  transcribing: "Transcribing",
  thinking: "Thinking",
  executing: "Working",
  speaking: "Speaking",
  approval: "Approve?",
  notice: "Notice",
  error: "Alert",
};
// Preview-only: demo/tray events play a sound on state entry. Real events get explicit "sound" events from Python.
const STATE_SOUND = {
  listening: "listen",
  dictating: "listen",
  transcribing: "transcribing",
  thinking: "thinking",
  speaking: "complete",
  error: "alert",
};
// Safety net: whatever the daemon forgets to clear, the island always returns to its idle capsule.
const IDLE_AFTER_MS = { speaking: 9000, error: 6000, executing: 20000, approval: 30000, notice: 9000,
                       thinking: 60000, listening: 45000, transcribing: 45000, dictating: 120000 };

const pill = document.getElementById("pill");
const iconEl = document.getElementById("icon");
const labelEl = document.getElementById("label");
const textEl = document.getElementById("text");
const ring = document.getElementById("ring");
const wave = document.getElementById("wave");
const rctx = ring.getContext("2d");
const wctx = wave.getContext("2d");

let icons = {};
let state = "idle";
let level = 0;          // smoothed 0..1
let targetLevel = 0;    // from daemon "level" events, else procedural
let externalLevelAt = 0;
let idleTimer = null;
let started = false;
const timers = new Map(); // id -> {label, ends, total, alarm}
const chip = document.getElementById("chip");

function fmt(ms) {
  const t = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = t % 60;
  const mm = String(m).padStart(h ? 2 : 1, "0"), ss = String(sec).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
function soonest() {
  let best = null;
  for (const t of timers.values()) if (!best || t.ends < best.ends) best = t;
  return best;
}
function renderTimers() {
  const now = Date.now();
  for (const [id, t] of timers) if (t.ends <= now) timers.delete(id);
  const n = timers.size;
  pill.dataset.timers = String(n);
  const t = soonest();
  if (!t) { chip.textContent = ""; return; }
  const left = t.ends - now;
  const extra = n > 1 ? ` +${n - 1}` : "";
  chip.textContent = fmt(left) + extra;
  if (state === "idle") {
    labelEl.textContent = (t.alarm ? "Alarm" : "Timer") + extra;
    textEl.textContent = fmt(left) + (t.label ? " · " + t.label : "");
    setIcon(t.alarm ? "alarm" : "timer");
  }
}
setInterval(renderTimers, 250);

const music = { playing: false, paused: false, title: "", artist: "", seenAt: 0 };
function setIcon(key) {
  iconEl.innerHTML = (key === "idle" && music.playing && icons.music) ? icons.music : (icons[key] || "");
}

function setState(next, text, preview) {
  const changed = next !== state;
  state = COLORS[next] ? next : "idle";
  pill.dataset.state = state;
  labelEl.textContent = LABELS[state];
  textEl.textContent = (text || "").replace(/^(?:KAZ\s*AI|KAZ)\s*:\s*/i, "").trim();
  setIcon(state);

  if (changed) {
    pill.classList.remove("pop");
    void pill.offsetWidth; // restart animation
    pill.classList.add("pop");
    const s = STATE_SOUND[state];
    if (preview && s) KazSounds.play(s);
  }

  if (state === "listening") hideCard();
  renderTimers();
  settleShape();
  clearTimeout(idleTimer);
  if (IDLE_AFTER_MS[state]) idleTimer = setTimeout(() => setState("idle", ""), IDLE_AFTER_MS[state]);
}

const powerEl = document.getElementById("power");
const hintEl = document.getElementById("hint");
const musicBtn = document.getElementById("musicbtn");
const mPrev = document.getElementById("mprev"), mNext = document.getElementById("mnext"), mGroup = document.getElementById("mgroup");
// Next/previous stay hidden until the pointer rests on the pause/play button.
mGroup.addEventListener("mouseenter", () => settleShape());
mGroup.addEventListener("mouseleave", () => settleShape());
mPrev.addEventListener("click", () => { window.kaz.media("previous"); music.seenAt = performance.now(); });
mNext.addEventListener("click", () => { window.kaz.media("next"); music.seenAt = performance.now(); });
function renderMusic() {
  if ((music.playing || music.paused) && performance.now() - music.seenAt > 30000) { music.playing = false; music.paused = false; } // daemon went quiet
  if (music.playing) pill.dataset.music = "1"; else delete pill.dataset.music;
  if (music.paused) pill.dataset.musicpaused = "1"; else delete pill.dataset.musicpaused;
  const track = music.title ? (music.artist ? `${music.title} · ${music.artist}` : music.title) : "";
  hintEl.textContent = music.playing ? (track || "Music playing") : music.paused ? (track ? `Paused · ${track}` : "Music paused") : "KAZ is on";
  const k = music.playing ? "pause" : "play";
  if (icons[k]) musicBtn.innerHTML = icons[k];
  const label = music.playing ? "Pause music" : "Play music";
  musicBtn.title = label; musicBtn.setAttribute("aria-label", label);
  if (state === "idle") setIcon("idle");
  settleShape();
}
setInterval(() => { if (music.playing || music.paused) renderMusic(); }, 5000);
musicBtn.addEventListener("click", () => {
  const wasPlaying = music.playing;
  window.kaz.media(wasPlaying ? "pause" : "play");
  music.playing = !wasPlaying; music.paused = wasPlaying; // optimistic; the daemon confirms on its next check
  music.seenAt = performance.now();
  renderMusic();
});
const typeBtn = document.getElementById("typebtn");
const settingsEl = document.getElementById("settings");
const settingsBtn = document.getElementById("settingsbtn");
const settingsClose = document.getElementById("settings-close");
const settingsSave = document.getElementById("settings-save");
const settingsMsg = document.getElementById("settings-msg");

const EYE_OPEN = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
const EYE_CLOSED = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M17.94 17.94A10.94 10.94 0 0 1 12 20c-7 0-11-8-11-8a21.8 21.8 0 0 1 5.06-5.94M9.9 4.24A10.94 10.94 0 0 1 12 4c7 0 11 8 11 8a21.8 21.8 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';

document.querySelectorAll("#settings [data-hotkey]").forEach((inp) => {
  let prev = "";
  inp.style.cursor = "pointer";
  inp.addEventListener("focus", () => {
    prev = inp.value;
    inp.value = "Press keys... (Esc to cancel)";
  });
  inp.addEventListener("blur", () => {
    if (inp.value.startsWith("Press keys")) inp.value = prev;
  });
  inp.addEventListener("keydown", (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Escape") { inp.value = prev; inp.blur(); return; }
    if (["Meta", "Control", "Alt", "Shift", "OS", "Super"].includes(e.key)) return;
    const mods = [];
    if (e.metaKey) mods.push("Super");
    if (e.ctrlKey) mods.push("Ctrl");
    if (e.altKey) mods.push("Alt");
    if (e.shiftKey) mods.push("Shift");
    let key = e.key;
    if (key === " ") key = "Space";
    else if (key.length === 1) key = key.toUpperCase();
    const combo = [...mods, key].join("+");
    prev = combo;
    inp.value = combo;
    inp.blur();
  });
});

document.querySelectorAll("#settings .spw").forEach((wrap) => {
  const inp = wrap.querySelector("input");
  const eye = document.createElement("button");
  eye.type = "button";
  eye.className = "seye";
  eye.setAttribute("aria-label", "Reveal secret");
  eye.setAttribute("aria-pressed", "false");
  eye.innerHTML = EYE_OPEN;
  eye.onclick = () => {
    const shown = inp.type === "text";
    inp.type = shown ? "password" : "text";
    eye.setAttribute("aria-pressed", String(!shown));
    eye.setAttribute("aria-label", shown ? "Reveal secret" : "Hide secret");
    eye.innerHTML = shown ? EYE_OPEN : EYE_CLOSED;
  };
  wrap.appendChild(eye);
});

document.querySelectorAll("#settings-tabs button").forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll("#settings-tabs button").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll("#settings .stab").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    const pane = document.querySelector(`#settings .stab[data-pane="${btn.dataset.tab}"]`);
    if (pane) pane.classList.add("active");
    settleShape();
  };
});

function populateSettings(data) {
  const cfg = data.config || {};
  document.querySelectorAll("#settings [data-cfg]").forEach((el) => {
    const val = cfg[el.dataset.cfg];
    if (el.type === "checkbox") el.checked = Boolean(val);
    else if (val !== undefined && val !== null) el.value = val;
  });
  const env = data.env || {};
  document.querySelectorAll("#settings [data-env]").forEach((el) => {
    if (env[el.dataset.env] !== undefined) el.value = env[el.dataset.env] || "";
  });
  const secrets = data.secrets || {};
  document.querySelectorAll("#settings [data-hint]").forEach((el) => {
    const info = secrets[el.dataset.hint];
    el.textContent = info && info.is_set ? `(${info.hint})` : "(unset)";
  });
  document.querySelectorAll("#settings [data-secret]").forEach((el) => { el.value = ""; });
}

async function openSettingsPanel() {
  if (!settingsEl) return;
  hideCard();
  settingsEl.classList.add("show");
  window.kaz.inputOpen();
  settleShape();
  settingsMsg.textContent = "Loading...";
  settingsMsg.className = "";
  const data = await window.kaz.loadSettings();
  if (data && data.error) {
    settingsMsg.textContent = data.error;
    settingsMsg.className = "err";
  } else {
    populateSettings(data || {});
    settingsMsg.textContent = "Ready";
    settingsMsg.className = "ok";
  }
}

function closeSettingsPanel() {
  if (!settingsEl) return;
  settingsEl.classList.remove("show");
  window.kaz.inputClose();
  settleShape();
}

if (settingsBtn) {
  settingsBtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.77 1.02 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>';
  settingsBtn.onclick = (e) => {
    e.stopPropagation();
    if (settingsEl && settingsEl.classList.contains("show")) closeSettingsPanel();
    else openSettingsPanel();
  };
}
if (settingsClose) settingsClose.onclick = () => closeSettingsPanel();
if (settingsSave) {
  settingsSave.onclick = async () => {
    settingsSave.disabled = true;
    settingsSave.classList.add("loading");
    settingsMsg.textContent = "Saving...";
    settingsMsg.className = "";
    const config = {};
    document.querySelectorAll("#settings [data-cfg]").forEach((el) => {
      const k = el.dataset.cfg;
      if (el.type === "checkbox") config[k] = el.checked;
      else if (el.type === "number") config[k] = el.value === "" ? 0 : Number(el.value);
      else config[k] = el.value;
    });
    const env = {};
    document.querySelectorAll("#settings [data-env]").forEach((el) => { env[el.dataset.env] = el.value; });
    document.querySelectorAll("#settings [data-secret]").forEach((el) => {
      if (el.value.trim()) env[el.dataset.secret] = el.value.trim();
    });
    const res = await window.kaz.saveSettings({ config, env });
    if (res && res.error) {
      settingsMsg.textContent = res.error;
      settingsMsg.className = "err";
    } else {
      populateSettings(res || {});
      settingsMsg.textContent = "Saved!";
      settingsMsg.className = "ok";
    }
    settingsSave.disabled = false;
    settingsSave.classList.remove("loading");
  };
}
const typeBox = document.getElementById("typebox");
const card = document.getElementById("card");
const copilotEl = document.getElementById("copilot");
const copilotFeed = document.getElementById("copilot-feed");
const copilotCompactBtn = document.getElementById("copilot-compact");
const copilotPinBtn = document.getElementById("copilot-pin");
const copilotCopyBtn = document.getElementById("copilot-copy");
const copilotClearBtn = document.getElementById("copilot-clear");
const copilotCloseBtn = document.getElementById("copilot-close");
const askPanel = document.getElementById("ask");
const askQuote = document.getElementById("askquote");
const askBox = document.getElementById("askbox");
window.kaz.onIcons((i) => { icons = i; setIcon(state); if (icons.power) powerEl.innerHTML = icons.power; if (icons.pause) musicBtn.innerHTML = icons.pause; if (icons.skipPrev) mPrev.innerHTML = icons.skipPrev; if (icons.skipNext) mNext.innerHTML = icons.skipNext; if (icons.keyboard) typeBtn.innerHTML = icons.keyboard; });
powerEl.addEventListener("click", () => {
  labelEl.textContent = "KAZ"; textEl.textContent = "Shutting down...";
  window.kaz.shutdown();
});

// Keep the window's mouse-active area glued to the pill (it animates in size), so only the pill takes hover/clicks.
let lastShape = "", settleUntil = 0;
function rectOf(el, pad) {
  const r = el.getBoundingClientRect();
  return { x: Math.max(0, Math.floor(r.left - pad)), y: Math.max(0, Math.floor(r.top - (el === pill ? 0 : pad))),
           width: Math.ceil(r.width + pad * 2), height: Math.ceil(r.height + pad + (el === pill ? 0 : pad)) };
}
function reportShape() {
  const rects = [rectOf(pill, 6)];
  if (card.classList.contains("show")) rects.push(rectOf(card, 2));
  if (copilotEl.classList.contains("show")) rects.push(rectOf(copilotEl, 2));
  if (settingsEl && settingsEl.classList.contains("show")) rects.push(rectOf(settingsEl, 2));
  if (askPanel.classList.contains("show")) rects.push(rectOf(askPanel, 2));
  const key = JSON.stringify(rects);
  if (key !== lastShape) { lastShape = key; window.kaz.setShape(rects); }
}
function frameShape() { reportShape(); if (performance.now() < settleUntil) requestAnimationFrame(frameShape); }
function settleShape(ms = 900) { settleUntil = performance.now() + ms; requestAnimationFrame(frameShape); }
pill.addEventListener("mouseenter", () => settleShape());
pill.addEventListener("mouseleave", () => settleShape());
setInterval(reportShape, 250);

// ---- typing ----
let typingOpenedAt = 0, typingTimer = null;
function armTypingTimer() {
  clearTimeout(typingTimer);
  typingTimer = setTimeout(closeTyping, typeBox.value ? 30000 : 10000); // always returns to normal on its own
}
function openTyping() {
  if (pill.dataset.typing) return;
  typingOpenedAt = performance.now();
  pill.dataset.typing = "1";
  if (icons.keyboard) setIcon("keyboard");
  window.kaz.inputOpen();
  settleShape(1200);
  armTypingTimer();
  setTimeout(() => typeBox.focus(), 120);
}
function closeTyping() {
  if (!pill.dataset.typing) return;
  clearTimeout(typingTimer);
  delete pill.dataset.typing;
  setIcon(state);
  typeBox.value = "";
  typeBox.blur();
  window.kaz.inputClose();
  settleShape();
}
typeBtn.addEventListener("click", openTyping);
typeBox.addEventListener("input", armTypingTimer);
// Pointer left the island while the box is empty and unfocused: close it.
pill.addEventListener("mouseleave", () => {
  setTimeout(() => { if (pill.dataset.typing && !typeBox.value && !pill.matches(":hover") && !document.hasFocus()) closeTyping(); }, 1500);
});
typeBox.addEventListener("keydown", (e) => {
  if (e.key === "Escape") return closeTyping();
  if (e.key === "Enter") {
    const t = typeBox.value.trim();
    closeTyping();
    if (t) { hideCard(); setState("thinking", t); window.kaz.sendText(t); }
  }
});
window.addEventListener("blur", () => { if (performance.now() - typingOpenedAt > 600) closeTyping(); setTimeout(() => { if (!document.hasFocus()) closeAsk(); }, 800); });

// ---- Ask KAZ about highlighted text ----
let askText = "", askTimer = null;
function openAsk(text) {
  askText = text;
  askQuote.textContent = text.length > 240 ? text.slice(0, 240) + "..." : text;
  askBox.value = "";
  askPanel.classList.add("show");
  hideCard();
  hideCopilot();
  window.kaz.inputOpen();
  settleShape(1200);
  clearTimeout(askTimer);
  askTimer = setTimeout(closeAsk, 25000);
  setTimeout(() => askBox.focus(), 120);
}
function closeAsk() {
  if (!askPanel.classList.contains("show")) return;
  clearTimeout(askTimer);
  askPanel.classList.remove("show");
  askBox.value = "";
  askBox.blur();
  window.kaz.inputClose();
  settleShape();
}
function sendAsk(mode, question) {
  const text = askText;
  closeAsk();
  setState("thinking", mode === "ask" ? question : mode[0].toUpperCase() + mode.slice(1) + "ing...");
  window.kaz.askSelection({ mode, text, question: question || "" });
}
askPanel.querySelectorAll("#askbtns button").forEach((b) => b.addEventListener("click", () => sendAsk(b.dataset.mode)));
askBox.addEventListener("input", () => { clearTimeout(askTimer); askTimer = setTimeout(closeAsk, 30000); });
askBox.addEventListener("keydown", (e) => {
  if (e.key === "Escape") return closeAsk();
  if (e.key === "Enter" && askBox.value.trim()) sendAsk("ask", askBox.value.trim());
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeAsk(); closeTyping(); } });

// ---- reply card ----
let cardTimer = null;
function showCard(text) {
  hideCopilot();
  card.textContent = text;
  card.classList.add("show");
  clearTimeout(cardTimer);
  cardTimer = setTimeout(hideCard, Math.min(30000, 7000 + text.length * 50));
  settleShape();
}
function hideCard() { card.classList.remove("show"); settleShape(); }
card.addEventListener("click", hideCard);

// ---- Interview Copilot Q&A feed card ----
const copilotEntries = [];
let copilotCompact = false;
let copilotPinned = true;
let copilotCopyTimer = null;

function renderCopilot() {
  copilotFeed.replaceChildren();
  copilotEntries.forEach((entry, idx) => {
    const item = document.createElement("div");
    item.className = idx === 0 ? "copilot-item latest" : "copilot-item";
    item.textContent = entry.text;
    copilotFeed.appendChild(item);
  });
  copilotFeed.scrollTop = 0;
}
function showCopilot() {
  hideCard();
  copilotEl.classList.add("show");
  settleShape();
}
function hideCopilot() {
  if (!copilotEl.classList.contains("show")) return;
  copilotEl.classList.remove("show");
  settleShape();
}
function clearCopilot() {
  copilotEntries.length = 0;
  renderCopilot();
  hideCopilot();
}
// Compact: orb-only pill, draggable anywhere. The main process already
// resized the window before forwarding the event here, so this side
// only flips the visuals: the feed card state plus the pill and body
// compact classes, and hides the reply card, Ask panel and typing box.
function setCopilotCompact(on) {
  copilotCompact = !!on;
  copilotEl.dataset.compact = copilotCompact ? "1" : "0";
  copilotCompactBtn.setAttribute("aria-pressed", copilotCompact ? "true" : "false");
  if (copilotCompact) pill.dataset.compact = "1";
  else delete pill.dataset.compact;
  document.body.classList.toggle("compact", copilotCompact);
  if (copilotCompact) { hideCard(); closeAsk(); closeTyping(); }
  settleShape();
}
function setCopilotPinned(on, notifyMain = true) {
  copilotPinned = !!on;
  copilotEl.dataset.pinned = copilotPinned ? "1" : "0";
  copilotPinBtn.setAttribute("aria-pressed", copilotPinned ? "true" : "false");
  copilotPinBtn.textContent = copilotPinned ? "Pinned" : "Unpinned";
  if (notifyMain) window.kaz.setAlwaysOnTop(copilotPinned);
}
function copyLatestCopilot() {
  const latest = copilotEntries[0] ? copilotEntries[0].text : "";
  if (!latest) return;
  window.kaz.copyText(latest);
  copilotCopyBtn.textContent = "Copied";
  clearTimeout(copilotCopyTimer);
  copilotCopyTimer = setTimeout(() => { copilotCopyBtn.textContent = "Copy"; }, 1200);
}

copilotCompactBtn.addEventListener("click", () => setCopilotCompact(!copilotCompact));
copilotPinBtn.addEventListener("click", () => setCopilotPinned(!copilotPinned, true));
copilotCopyBtn.addEventListener("click", copyLatestCopilot);
copilotClearBtn.addEventListener("click", clearCopilot);
copilotCloseBtn.addEventListener("click", hideCopilot);

window.kaz.onEvent((evt) => {
  if (!evt || typeof evt !== "object") return;
  if (evt.type === "copilot") {
    if (typeof evt.compact === "boolean") setCopilotCompact(evt.compact);
    return;
  }
  if (evt.type === "state") {
    if (!started) { started = true; if (evt.state === "idle") KazSounds.play("startup"); }
    setState(evt.state, evt.text, evt.preview);
  } else if (evt.type === "level") {
    targetLevel = Math.max(0, Math.min(1, Number(evt.v) || 0));
    externalLevelAt = performance.now();
    pushLevel(targetLevel);
  } else if (evt.type === "music") {
    music.playing = !!evt.playing; music.paused = !!evt.paused; music.title = String(evt.title || ""); music.artist = String(evt.artist || ""); music.seenAt = performance.now();
    renderMusic();
  } else if (evt.type === "reply") {
    showCard(String(evt.text || ""));
  } else if (evt.type === "copilot") {
    const action = evt.action || "";
    if (action === "answer" || (typeof evt.text === "string" && evt.text && action !== "hide")) {
      const text = String(evt.text || "").trim();
      if (text) {
        copilotEntries.unshift({ text, ts: Date.now() });
        if (copilotEntries.length > 25) copilotEntries.length = 25;
        renderCopilot();
        showCopilot();
      }
    } else if (action === "hide") {
      hideCopilot();
    } else if (action === "clear") {
      clearCopilot();
    }
    if (typeof evt.compact === "boolean") setCopilotCompact(evt.compact);
    if (typeof evt.always_on_top === "boolean") setCopilotPinned(evt.always_on_top, false);
  } else if (evt.type === "selection") {
    openAsk(String(evt.text || ""));
  } else if (evt.type === "input") {
    openTyping();
  } else if (evt.type === "settings") {
    if (evt.open) openSettingsPanel(); else closeSettingsPanel();
  } else if (evt.type === "timer") {
    if (evt.action === "clear") timers.clear();
    else if (evt.action === "add" && evt.alarm) { /* alarms never hold the island open */ }
    else if (evt.action === "add") timers.set(evt.id, { label: evt.label || "", ends: evt.ends_at, total: evt.duration || 1, alarm: !!evt.alarm });
    else timers.delete(evt.id);
    renderTimers();
  } else if (evt.type === "sound") {
    KazSounds.play(evt.name);
  }
});

// ---------- canvas effects ----------
function procLevel(t) {
  // Used when the daemon isn't sending real levels yet.
  switch (state) {
    case "listening": case "dictating": return 0.35 + 0.35 * Math.abs(Math.sin(t / 210)) * (0.6 + 0.4 * Math.sin(t / 530));
    case "speaking": return 0.3 + 0.45 * Math.abs(Math.sin(t / 160)) * Math.abs(Math.sin(t / 370 + 1));
    case "transcribing": return 0.25 + 0.15 * Math.sin(t / 90);
    case "thinking": return 0.2 + 0.1 * Math.sin(t / 300);
    case "executing": return 0.3;
    default: return 0.05;
  }
}

function drawRing(t, color) {
  const w = ring.width, c = w / 2;
  rctx.clearRect(0, 0, w, w);
  const tm = state === "idle" ? soonest() : null;
  if (tm) {
    const frac = Math.max(0, Math.min(1, (tm.ends - Date.now()) / tm.total));
    rctx.lineWidth = 2;
    rctx.strokeStyle = "#fbbf24";
    rctx.globalAlpha = 0.25;
    rctx.beginPath(); rctx.arc(c, c, 22, 0, Math.PI * 2); rctx.stroke();
    rctx.globalAlpha = 1;
    rctx.beginPath(); rctx.arc(c, c, 22, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * frac); rctx.stroke();
    return;
  }
  if (state === "idle") return;
  const base = 22;
  rctx.lineWidth = 2;
  rctx.strokeStyle = color;
  if (state === "thinking" || state === "executing" || state === "transcribing") {
    // spinning arc
    const a = (t / (state === "executing" ? 380 : 700)) % (Math.PI * 2);
    rctx.globalAlpha = 0.9;
    rctx.beginPath();
    rctx.arc(c, c, base, a, a + Math.PI * 1.3);
    rctx.stroke();
    rctx.globalAlpha = 0.25;
    rctx.beginPath();
    rctx.arc(c, c, base, 0, Math.PI * 2);
    rctx.stroke();
  } else {
    // pulsing rings driven by level
    for (let i = 0; i < 2; i++) {
      const ph = ((t / 900) + i * 0.5) % 1;
      rctx.globalAlpha = (1 - ph) * (0.25 + level * 0.6);
      rctx.beginPath();
      rctx.arc(c, c, base - 2 + ph * (8 + level * 6), 0, Math.PI * 2);
      rctx.stroke();
    }
  }
  rctx.globalAlpha = 1;
}

// ---- waveform ----
// While you speak or KAZ speaks, the bars are a scrolling history of the REAL loudness sent by the daemon (microphone
// frames / the reply's audio). They go flat in silence. Other busy states (thinking...) show a plain activity pattern.
const BARS = 18;
const hist = new Array(BARS).fill(0);
const barH = new Array(BARS).fill(0.05);
let lastPushAt = 0;
function pushLevel(v) { hist.shift(); hist.push(v); lastPushAt = performance.now(); }
const isVoiceState = () => state === "listening" || state === "dictating" || state === "speaking";

function drawWave(t, color) {
  const w = wave.width, h = wave.height;
  wctx.clearRect(0, 0, w, h);
  if (state === "idle") return;
  const gap = 3, bw = (w - gap * (BARS - 1)) / BARS;
  const voice = isVoiceState();
  wctx.fillStyle = color;
  for (let i = 0; i < BARS; i++) {
    let target;
    if (voice) target = hist[i];
    else if (state === "error") target = 0.05;
    else target = 0.12 + 0.18 * (0.5 + 0.5 * Math.sin(t / 260 + i * 0.6));   // "working" pattern, not audio
    barH[i] += (target - barH[i]) * (target > barH[i] ? 0.6 : 0.3);
    const bh = Math.max(4, 4 + barH[i] * (h - 4));
    const x = i * (bw + gap), y = (h - bh) / 2;
    wctx.beginPath();
    wctx.roundRect(x, y, bw, bh, bw / 2);
    wctx.fill();
  }
}

function frame(t) {
  const now = performance.now();
  const voice = isVoiceState();
  const fresh = now - externalLevelAt < 350;
  if (voice && !fresh && now - lastPushAt > 60) pushLevel(0);   // silence: let the bars settle flat
  const want = voice ? (fresh ? targetLevel : 0) : procLevel(t);
  level += (want - level) * (want > level ? 0.5 : 0.2);
  const color = COLORS[state];
  drawRing(t, color);
  drawWave(t, color);
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
