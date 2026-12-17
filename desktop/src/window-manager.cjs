const path = require("node:path");
const { isInternalNavigation, externalHttpUrl } = require("./navigation-policy.cjs");
const { openVerifyWindow } = require("./verification.cjs");

// 迷你监控窗口的默认尺寸和显示选项。
const WINDOW_PRESETS = {
  mini: {
    title: "课舟 · 迷你监控",
    width: 340,
    height: 220,
    minWidth: 280,
    minHeight: 160,
    frame: false,
    alwaysOnTop: true,
    skipTaskbar: true,
  },
};

// 未注册 route 的兜底形态：仍可开通用小窗（渲染端可覆盖字段）。
const FALLBACK_PRESET = {
  title: "课舟窗口",
  width: 360,
  height: 420,
  minWidth: 240,
  minHeight: 160,
};

// 渲染进程允许覆盖的字段白名单——其余 BrowserWindow 选项一律不透传。
const PRESET_KEYS = ["title", "width", "height", "minWidth", "minHeight", "frame", "alwaysOnTop", "skipTaskbar"];

function resolvePreset(route, override) {
  const preset = { ...(Object.hasOwn(WINDOW_PRESETS, route) ? WINDOW_PRESETS[route] : FALLBACK_PRESET) };
  if (override && typeof override === "object") {
    for (const key of PRESET_KEYS) {
      const value = override[key];
      if (key === "title" && typeof value === "string") preset[key] = value.slice(0, 128);
      if (["width", "height", "minWidth", "minHeight"].includes(key) && Number.isFinite(value))
        preset[key] = Math.min(8192, Math.round(value));
      if (["alwaysOnTop", "frame", "skipTaskbar"].includes(key) && typeof value === "boolean")
        preset[key] = value;
    }
  }
  // 钳制下限，防止渲染端开出 0 尺寸/负尺寸窗口。
  preset.width = Math.max(200, Number(preset.width) || FALLBACK_PRESET.width);
  preset.height = Math.max(140, Number(preset.height) || FALLBACK_PRESET.height);
  preset.minWidth = Math.max(120, Number(preset.minWidth) || FALLBACK_PRESET.minWidth);
  preset.minHeight = Math.max(100, Number(preset.minHeight) || FALLBACK_PRESET.minHeight);
  return preset;
}

function live(win) {
  return win && !win.isDestroyed();
}

function validRoute(route) {
  return typeof route === "string" && /^[a-z][a-z0-9_-]{0,63}$/i.test(route);
}

// 窗口生命周期独立于后端进程。IPC 和主窗监听器各挂一次，重连时只替换服务地址。
function createWindowManager({ BrowserWindow, shell, session, ipcMain, icon, smokeMode, onMainClosed }) {
  const children = new Map();
  let main = null;
  let baseUrl = null;

  function openExternal(url) {
    const target = externalHttpUrl(url);
    if (target) void shell.openExternal(target).catch(() => {});
  }

  function configure(win) {
    const contents = win.webContents;
    contents.setWindowOpenHandler(({ url }) => {
      if (baseUrl && !isInternalNavigation(url, baseUrl)) openExternal(url);
      return { action: "deny" };
    });
    contents.on("will-navigate", (event, url) => {
      if (baseUrl && isInternalNavigation(url, baseUrl)) return;
      event.preventDefault();
      if (baseUrl) openExternal(url);
    });
    contents.on("will-redirect", (event, url) => {
      if (!baseUrl || !isInternalNavigation(url, baseUrl)) event.preventDefault();
    });
  }

  function create(options) {
    const win = new BrowserWindow({
      ...options, icon, show: false, autoHideMenuBar: true, backgroundColor: "#f5f7fb",
      webPreferences: {
        preload: path.join(__dirname, "preload.cjs"),
        contextIsolation: true, nodeIntegration: false, sandbox: true,
      },
    });
    configure(win);
    return win;
  }

  async function connect(url) {
    if (baseUrl && baseUrl !== url) disconnect();
    baseUrl = url;
    if (!live(main)) {
      main = create({ width: 1280, height: 850, minWidth: 920, minHeight: 640, title: "课舟 CourseArk" });
      main.once("ready-to-show", () => {
        if (!smokeMode && live(main)) main.show();
      });
      main.once("closed", () => {
        main = null;
        disconnect();
        onMainClosed();
      });
    }
    await main.loadURL(url);
  }

  function disconnect() {
    baseUrl = null;
    for (const win of children.values()) {
      if (live(win)) win.destroy();
    }
    children.clear();
  }

  function focus() {
    if (!live(main) || smokeMode) return;
    if (main.isMinimized()) main.restore();
    main.focus();
    for (const win of children.values()) {
      if (live(win) && win.isVisible()) win.focus();
    }
  }

  async function openPanel(route, override) {
    if (!baseUrl || !validRoute(route)) return false;
    let win = children.get(route);
    if (!live(win)) {
      const preset = resolvePreset(route, override);
      win = create(preset);
      if (preset.alwaysOnTop === true) win.setAlwaysOnTop(true, "screen-saver");
      win.once("closed", () => {
        if (children.get(route) === win) children.delete(route);
      });
      children.set(route, win);
      try {
        await win.loadURL(`${baseUrl}/#/${route}`);
      } catch {
        if (live(win)) win.destroy();
        return false;
      }
    }
    if (!live(win)) return false;
    if (!smokeMode) {
      if (live(main) && main.isMinimized()) main.restore();
      if (!win.isVisible()) win.show();
      win.focus();
    }
    return true;
  }

  function closePanel(route) {
    if (!validRoute(route)) return false;
    const win = children.get(route);
    if (live(win)) win.hide();
    return true;
  }

  function notify(data) {
    if (live(main) && baseUrl && isInternalNavigation(main.webContents.getURL(), baseUrl)) {
      main.webContents.send("verify:captured", data);
    }
  }

  function register(name, handler, mainOnly = false) {
    ipcMain.handle(name, (event, ...args) => {
      const frame = event.senderFrame;
      if (!baseUrl || !live(main) || !frame || frame !== event.sender.mainFrame ||
          !isInternalNavigation(frame.url, baseUrl)) return false;
      if (event.sender !== main.webContents && (mainOnly || ![...children].some(
        ([route, win]) => validRoute(route) && live(win) && win.webContents === event.sender,
      ))) return false;
      return handler(...args);
    });
  }
  register("mini:open", () => openPanel("mini"));
  register("mini:close", () => closePanel("mini"));
  register("windows:open", openPanel);
  register("windows:close", closePanel);
  register("verify:open", (payload) => openVerifyWindow(payload, {
    BrowserWindow, session, shell, icon, windows: children, notify,
  }), true);
  register("verify:retain", (ids) => {
    if (!Array.isArray(ids)) return false;
    const active = new Set(ids);
    for (const [key, win] of children) {
      if (key.startsWith("verify:") && !active.has(key.slice(7)) && live(win)) win.destroy();
    }
    return true;
  }, true);
  return { connect, disconnect, focus, get main() { return main; } };
}

module.exports = { createWindowManager };
