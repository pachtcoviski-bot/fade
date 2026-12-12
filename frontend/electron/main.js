const { app, BrowserWindow, ipcMain, screen, Tray, Menu, nativeImage } = require("electron");
const path = require("path");

let rgbStrips = []; // 4 barras nativas de 5px (topo, direita, baixo, esquerda)
let avatarWin = null;
let dashboardWin = null;
let tray = null;
let isQuitting = false;
let rgbOverrideTimer = null;

const state = {
  avatarVisible: true,
  rgbVisible: true,
  currentRgbState: "idle",
};

function createFadeIcon() {
  const svg = `
    <svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
      <defs>
        <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#00f0ff"/>
          <stop offset="100%" stop-color="#a855f7"/>
        </linearGradient>
      </defs>
      <rect x="4" y="4" width="56" height="56" rx="16" fill="#0b0f1a" stroke="url(#g)" stroke-width="4"/>
      <text x="32" y="43" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-weight="800" font-size="32" fill="url(#g)">F</text>
    </svg>`;
  return nativeImage.createFromDataURL(
    "data:image/svg+xml;base64," + Buffer.from(svg).toString("base64")
  );
}

function getStripSpecs() {
  const { x, y, width, height } = screen.getPrimaryDisplay().bounds;
  const W = 24; // Faixa transparente de 24px (5px LED + brilho neon suave; não aciona bug fullscreen do DWM)
  return [
    { name: "top",    x,              y,               width, height: W },
    { name: "bottom", x,              y: y + height - W, width, height: W },
    { name: "left",   x,              y,               width: W, height },
    { name: "right",  x: x + width - W, y,             width: W, height },
  ];
}

function createRgbBorderStrips() {
  const specs = getStripSpecs();
  rgbStrips = specs.map((spec) => {
    const win = new BrowserWindow({
      x: spec.x,
      y: spec.y,
      width: spec.width,
      height: spec.height,
      minWidth: 1,
      minHeight: 1,
      transparent: true,
      backgroundColor: "#00000000",
      frame: false,
      alwaysOnTop: true,
      skipTaskbar: true,
      focusable: false,
      resizable: false,
      movable: false,
      hasShadow: false,
      show: false,
      webPreferences: {
        preload: path.join(__dirname, "preload.js"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });

    win.setAlwaysOnTop(true, "screen-saver", 2);
    win.setIgnoreMouseEvents(true, { forward: false });
    win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
    win.loadFile(path.join(__dirname, "../src/rgb_strip.html"), {
      query: { edge: spec.name },
    });
    return win;
  });

  // Mostra pulso RGB de 4 segundos ao abrir para confirmação visual imediata nas 4 bordas
  setTimeout(() => {
    applyRgbState("thinking", true);
    setTimeout(() => {
      if (!rgbOverrideTimer && state.currentRgbState === "thinking") {
        applyRgbState("idle", true);
      }
    }, 4000);
  }, 700);
}

function applyRgbState(newState, force = false) {
  if (!force && rgbOverrideTimer) return;
  state.currentRgbState = newState || "idle";
  const shouldShow = state.rgbVisible && state.currentRgbState !== "idle";

  for (const win of rgbStrips) {
    if (!win || win.isDestroyed()) continue;
    if (shouldShow) {
      win.webContents.send("rgb:override-state", state.currentRgbState);
      win.setOpacity(state.currentRgbState === "private" ? 0.65 : 0.96);
      if (!win.isVisible()) win.showInactive();
      win.setAlwaysOnTop(true, "screen-saver", 2);
    } else {
      if (win.isVisible()) win.hide();
    }
  }
}

function createAvatarWindow() {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;
  const winW = 340;
  const winH = 460;

  avatarWin = new BrowserWindow({
    x: width - winW - 24,
    y: height - winH - 12,
    width: winW,
    height: winH,
    transparent: true,
    frame: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    hasShadow: false,
    resizable: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  avatarWin.setAlwaysOnTop(true, "floating");
  avatarWin.setIgnoreMouseEvents(true, { forward: true });
  avatarWin.loadFile(path.join(__dirname, "../src/avatar.html"));
}

function createDashboardWindow() {
  const icon = createFadeIcon();
  dashboardWin = new BrowserWindow({
    width: 1080,
    height: 700,
    minWidth: 820,
    minHeight: 560,
    title: "Fade — Painel de Controle",
    backgroundColor: "#090d16",
    icon,
    show: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  dashboardWin.setMenuBarVisibility(false);
  dashboardWin.loadFile(path.join(__dirname, "../src/dashboard.html"));
  dashboardWin.once("ready-to-show", () => {
    if (dashboardWin.isMinimized()) dashboardWin.restore();
    dashboardWin.center();
    dashboardWin.show();
    dashboardWin.focus();
  });

  dashboardWin.on("close", (e) => {
    if (!isQuitting) {
      e.preventDefault();
      dashboardWin.minimize();
    }
  });
}

function createTray() {
  tray = new Tray(createFadeIcon());
  tray.setToolTip("Fade — Assistente Pessoal do TK");
  const menu = Menu.buildFromTemplate([
    {
      label: "Abrir Dashboard da Fade",
      click: () => {
        if (dashboardWin) {
          dashboardWin.restore();
          dashboardWin.show();
          dashboardWin.focus();
        }
      },
    },
    { label: "Mostrar / Ocultar Mini Humana 3D", click: () => toggleAvatar() },
    { label: "Ligar / Desligar Borda LED RGB", click: () => toggleRgb() },
    { type: "separator" },
    {
      label: "Encerrar Fade Desktop",
      click: () => {
        isQuitting = true;
        app.quit();
      },
    },
  ]);
  tray.setContextMenu(menu);
  tray.on("click", () => {
    if (dashboardWin) {
      dashboardWin.restore();
      dashboardWin.show();
      dashboardWin.focus();
    }
  });
}

function toggleAvatar() {
  state.avatarVisible = !state.avatarVisible;
  if (avatarWin && !avatarWin.isDestroyed()) {
    if (state.avatarVisible) avatarWin.showInactive();
    else avatarWin.hide();
  }
  return state.avatarVisible;
}

function toggleRgb() {
  state.rgbVisible = !state.rgbVisible;
  applyRgbState(state.currentRgbState, true);
  return state.rgbVisible;
}

function registerIpc() {
  ipcMain.on("avatar:set-ignore-mouse", (_evt, ignore) => {
    if (avatarWin && !avatarWin.isDestroyed()) {
      avatarWin.setIgnoreMouseEvents(Boolean(ignore), { forward: true });
    }
  });

  ipcMain.on("avatar:move-by", (_evt, dx, dy) => {
    if (avatarWin && !avatarWin.isDestroyed()) {
      const [x, y] = avatarWin.getPosition();
      avatarWin.setPosition(Math.round(x + dx), Math.round(y + dy));
    }
  });

  // Recebe eventos de estado em tempo real do Dashboard/Avatar WS para acender/apagar as 4 barras RGB
  ipcMain.on("rgb:sync-state", (_evt, st) => {
    applyRgbState(st, false);
  });

  ipcMain.handle("ui:toggle-avatar", () => toggleAvatar());
  ipcMain.handle("ui:toggle-rgb", () => toggleRgb());
  ipcMain.handle("ui:reset-avatar-pos", () => {
    if (avatarWin && !avatarWin.isDestroyed()) {
      const { width, height } = screen.getPrimaryDisplay().workAreaSize;
      avatarWin.setBounds({ x: width - 364, y: height - 472, width: 340, height: 460 });
    }
    return true;
  });
  ipcMain.handle("ui:get-state", () => ({ ...state }));
  ipcMain.handle("ui:test-rgb", (_evt, testState) => {
    if (rgbOverrideTimer) clearTimeout(rgbOverrideTimer);
    if (testState === "idle") {
      rgbOverrideTimer = null;
      applyRgbState("idle", true);
    } else {
      applyRgbState(testState, true);
      rgbOverrideTimer = setTimeout(() => {
        rgbOverrideTimer = null;
        applyRgbState("idle", true);
      }, 6000);
    }
    return true;
  });
  ipcMain.handle("ui:test-emotion", (_evt, emotion) => {
    if (avatarWin && !avatarWin.isDestroyed()) {
      avatarWin.webContents.send("avatar:override-emotion", emotion);
    }
    return true;
  });
}

app.whenReady().then(() => {
  registerIpc();
  createRgbBorderStrips();
  createAvatarWindow();
  createDashboardWindow();
  createTray();

  screen.on("display-metrics-changed", () => {
    const specs = getStripSpecs();
    rgbStrips.forEach((win, idx) => {
      if (win && !win.isDestroyed() && specs[idx]) {
        const s = specs[idx];
        win.setBounds({ x: s.x, y: s.y, width: s.width, height: s.height });
      }
    });
  });
});

app.on("before-quit", () => {
  isQuitting = true;
});

app.on("window-all-closed", () => {
  app.quit();
});
