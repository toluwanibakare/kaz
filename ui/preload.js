"use strict";
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("kaz", {
  onEvent: (cb) => ipcRenderer.on("event", (_e, evt) => cb(evt)),
  onIcons: (cb) => ipcRenderer.on("icons", (_e, icons) => cb(icons)),
  setShape: (rect) => ipcRenderer.send("ui:shape", rect),
  shutdown: () => ipcRenderer.send("ui:shutdown"),
  inputOpen: () => ipcRenderer.send("ui:input-open"),
  inputClose: () => ipcRenderer.send("ui:input-close"),
  sendText: (t) => ipcRenderer.send("ui:text", t),
  media: (a) => ipcRenderer.send("ui:media", a),
  askSelection: (payload) => ipcRenderer.send("ui:ask", payload),
  setAlwaysOnTop: (on) => ipcRenderer.send("ui:always-on-top", !!on),
  copyText: (t) => ipcRenderer.send("ui:copy", t),
  openSettings: () => ipcRenderer.send("ui:settings"),
  loadSettings: () => ipcRenderer.invoke("ui:settings-load"),
  saveSettings: (payload) => ipcRenderer.invoke("ui:settings-save", payload),
});
