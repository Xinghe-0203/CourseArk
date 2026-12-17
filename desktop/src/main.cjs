const path = require("node:path");
const fs = require("node:fs");
const { randomBytes } = require("node:crypto");
const { app, BrowserWindow, dialog, ipcMain, shell, session } = require("electron");
const { createWindowManager } = require("./window-manager.cjs");
const { developmentPython, selectLoopbackPort, startBackend, stopBackend } = require("./server-manager.cjs");

// 保留已安装版本的数据目录 %APPDATA%\AutoCxWebUI。
app.setName("AutoCxWebUI");

const smokeMode = process.env.AUTOCXWEBUI_ELECTRON_SMOKE === "1";
let windows = null;
let backend = null;
let launching = null;
let quitting = false;
let stopped = false;
let exitDialogOpen = false;

function runtimePaths() {
  if (app.isPackaged) {
    return {
      appRoot: path.join(process.resourcesPath, "app-runtime"),
      pythonPath: path.join(process.resourcesPath, "python", "python.exe"),
    };
  }
  const appRoot = path.resolve(__dirname, "..", "..");
  return { appRoot, pythonPath: developmentPython(appRoot) };
}

function windowIconPath() {
  const icon = path.join(__dirname, "..", "assets", "icon.ico");
  return fs.existsSync(icon) ? icon : undefined;
}

async function startDesktop() {
  const port = await selectLoopbackPort();
  if (quitting) return;
  const shutdownToken = randomBytes(32).toString("hex");
  launching = startBackend({
    ...runtimePaths(),
    dataDir: process.env.AUTOCXWEBUI_DATA_DIR || app.getPath("userData"),
    port, shutdownToken,
  }).then((result) => ({ ...result, shutdownToken }));
  try {
    backend = await launching;
  } finally {
    launching = null;
  }
  if (quitting) return;
  const current = backend;
  current.child.once("exit", (code, signal) => {
    if (quitting || backend !== current) return;
    backend = null;
    windows.disconnect();
    void handleBackendExit(code, signal, current.getOutput());
  });
  await windows.connect(current.baseUrl);
  if (smokeMode) {
    const { checkDesktop } = require("./smoke.cjs");
    await checkDesktop(windows.main, session);
    writeMarker("READY " + current.baseUrl);
    app.quit();
  }
}

function writeMarker(message) {
  const marker = process.env.AUTOCXWEBUI_ELECTRON_SMOKE_READY_FILE;
  if (marker) fs.writeFileSync(marker, message + "\n", "utf8");
}

function failStartup(error) {
  if (quitting) return;
  if (smokeMode) {
    writeMarker("ERROR " + (error.stack || error.message));
    process.exitCode = 1;
  } else {
    dialog.showErrorBox("CourseArk 启动失败", error.message);
  }
  app.quit();
}

async function handleBackendExit(code, signal, output) {
  if (exitDialogOpen || quitting) return;
  if (smokeMode) return failStartup(new Error("Backend exited during smoke test"));
  exitDialogOpen = true;
  try {
    const result = await dialog.showMessageBox(windows.main, {
      type: "error",
      title: "CourseArk 服务已停止",
      message: "本机服务意外退出。",
      detail: [`后端进程已退出（code=${code ?? "-"}, signal=${signal ?? "-"}）。`, output]
        .filter(Boolean).join("\n\n"),
      buttons: ["重新启动", "退出应用"],
      defaultId: 0, cancelId: 1, noLink: true,
    });
    if (quitting) return;
    if (result.response !== 0) return app.quit();
  } catch (error) {
    return failStartup(error);
  } finally {
    exitDialogOpen = false;
  }
  await startDesktop().catch(failStartup);
}

async function shutdown() {
  windows?.disconnect();
  const current = backend || await launching?.catch(() => null);
  backend = null;
  if (current) await stopBackend(current);
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    windows?.focus();
    if (backend?.baseUrl && !quitting) {
      fetch(new URL("/api/accounts/sync-on-open", backend.baseUrl), {
        method: "POST", signal: AbortSignal.timeout(5000), redirect: "error",
      }).catch(() => { /* 服务正在启动或关闭时，由下次打开接管 */ });
    }
  });
  app.whenReady().then(() => {
    if (quitting) return;
    windows = createWindowManager({
      BrowserWindow, shell, session, ipcMain, icon: windowIconPath(), smokeMode,
      onMainClosed: () => { if (!quitting) app.quit(); },
    });
    return startDesktop();
  }).catch(failStartup);

  app.on("window-all-closed", () => {
    if (!quitting) app.quit();
  });
  app.on("before-quit", (event) => {
    if (stopped) return;
    event.preventDefault();
    if (quitting) return;
    quitting = true;
    void shutdown().catch(() => {
      process.exitCode = 1;
    }).finally(() => {
      stopped = true;
      app.quit();
    });
  });
}
