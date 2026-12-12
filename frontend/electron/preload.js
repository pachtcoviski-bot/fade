const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("fadeDesktop", {
  setIgnoreMouse: (ignore) => ipcRenderer.send("avatar:set-ignore-mouse", ignore),
  moveAvatarBy: (dx, dy) => ipcRenderer.send("avatar:move-by", dx, dy),
  syncRgbState: (st) => ipcRenderer.send("rgb:sync-state", st),
  toggleAvatar: () => ipcRenderer.invoke("ui:toggle-avatar"),
  toggleRgb: () => ipcRenderer.invoke("ui:toggle-rgb"),
  resetAvatarPos: () => ipcRenderer.invoke("ui:reset-avatar-pos"),
  getUiState: () => ipcRenderer.invoke("ui:get-state"),
  testRgbState: (state) => ipcRenderer.invoke("ui:test-rgb", state),
  testEmotion: (emotion) => ipcRenderer.invoke("ui:test-emotion", emotion),
  onRgbOverride: (cb) => ipcRenderer.on("rgb:override-state", (_e, st) => cb(st)),
  onAvatarEmotionOverride: (cb) => ipcRenderer.on("avatar:override-emotion", (_e, em) => cb(em)),
});
