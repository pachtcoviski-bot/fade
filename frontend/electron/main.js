const { app, BrowserWindow, ipcMain, screen, Tray, Menu, nativeImage } = require("electron");
const path = require("path");

// Garante transparência suave e WebGL acelerado na RX 580
app.commandLine.appendSwitch("enable-transparent-visuals");

let rgbWin = null;
let avatarWin = null;
let dashboardWin = null;
let tray = null;
let isQuitting = false;

const state = {
  avatarVisible: true,
  rgbVisible: true,
};

function createFadeIcon() {
  // Ícone vetorial SVG simples em neon ciano/violeta para barra de tarefas e bandeja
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

function createRgbBorderWindow() {
  const display = screen.getPrimaryDisplay();
  const { x, y, width, height } = display.bounds;

  rgbWin = new BrowserWindow({
    x,
    y,
    width,
    height,
    transparent: true,
    backgroundColor: "#00000000",
    frame: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    focusable: false,
    resizable: false,
    movable: false,
    hasShadow: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  rgbWin.setAlwaysOnTop(true, "screen-saver", 1);
  rgbWin.setIgnoreMouseEvents(true, { forward: false });
  rgbWin.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  rgbWin.loadFile(path.join(__dirname, "../src/rgb_border.html"));
  rgbWin.once("ready-to-show", () => {
    rgbWin.setBounds({ x, y, width, height });
    rgbWin.showInactive();
  });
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
  // Começa deixando cliques vazarem nas áreas transparentes; o renderer alterna ao passar o mouse na personagem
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
    {
      label: "Mostrar / Ocultar Mini Humana 3D",
      click: () => toggleAvatar(),
    },
    {
      label: "Ligar / Desligar Borda LED RGB",
      click: () => toggleRgb(),
    },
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
  if (avatarWin) {
    if (state.avatarVisible) avatarWin.showInactive();
    else avatarWin.hide();
  }
  return state.avatarVisible;
}

function toggleRgb() {
  state.rgbVisible = !state.rgbVisible;
  if (rgbWin) {
    if (state.rgbVisible) rgbWin.showInactive();
    else rgbWin.hide();
  }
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
    if (rgbWin && !rgbWin.isDestroyed()) {
      rgbWin.webContents.send("rgb:override-state", testState);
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
  createRgbBorderWindow();
  createAvatarWindow();
  createDashboardWindow();
  createTray();

  screen.on("display-metrics-changed", () => {
    if (rgbWin && !rgbWin.isDestroyed()) {
      rgbWin.setBounds(screen.getPrimaryDisplay().bounds);
    }
  });
});

app.on("before-quit", () => {
  isQuitting = true;
});

app.on("window-all-closed", () => {
  app.quit();
});
