const { randomBytes } = require("node:crypto");
const { injectChaoxingCookies, captureChaoxingCookies } = require("./session-cookies.cjs");
const { externalHttpUrl, isExamPage } = require("./navigation-policy.cjs");

// 仅在用户手动完成验证并成功打开考试页面后通知主窗。验证窗没有 Node 或应用 IPC 权限。
const CHAOXING_HOST_RE = /^https:\/\/(?:[a-z0-9-]+\.)*chaoxing\.(?:com|cn|org\.cn)\//i;

async function reportCaptured(accountId, revision, url, win, notify) {
  if (win.isDestroyed()) return;
  win.setTitle("已捕获答题页地址，可回到课舟继续操作");
  const cookies = await captureChaoxingCookies(win.webContents.session).catch(() => []);
  if (!win.isDestroyed()) notify({ accountId, revision, url, cookies });
}

function attachAnswerCapture(win, accountId, revision, notify) {
  // 一个窗口只能回写一次。重试时重新获取账号的最新会话版本。
  const onNavigate = (_event, url, status) => {
    if (status < 200 || status >= 300 || !isExamPage(url)) return;
    win.webContents.removeListener("did-navigate", onNavigate);
    win.reported = true;
    void reportCaptured(accountId, revision, url, win, notify);
  };
  win.webContents.on("did-navigate", onNavigate);
}

async function openVerifyWindow(payload, { BrowserWindow, shell, session, icon, windows, notify }) {
  const accountId = typeof payload?.accountId === "string" ? payload.accountId : "";
  const url = typeof payload?.url === "string" ? payload.url : "";
  const revision = payload?.revision;
  if (typeof revision !== "string" || !/^[a-f0-9]{32}$/.test(revision)) return false;
  if (!accountId || !/^[A-Za-z0-9_-]{1,64}$/.test(accountId)) return false;

  const key = "verify:" + accountId;
  const existing = windows.get(key);
  if (existing && !existing.isDestroyed() && (existing.revision !== revision || existing.reported)) existing.destroy();
  if (existing && !existing.isDestroyed()) {
    if (!existing.isVisible()) existing.show();
    existing.focus();
    return true;
  }

  // 每次新建验证窗都使用临时分区。清除登录缓存后，旧持久分区不能恢复登录状态。
  const ses = session.fromPartition("verify-" + randomBytes(16).toString("hex"));

  const win = new BrowserWindow({
    width: 1180,
    height: 820,
    minWidth: 720,
    minHeight: 520,
    show: false,
    title: "学习通安全验证",
    autoHideMenuBar: true,
    backgroundColor: "#ffffff",
    icon,
    webPreferences: {
      // 只读窗口：不挂 preload、不开任何 Node 能力，验证操作全部由用户手动完成
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      session: ses,
    },
  });
  // 导航策略：学习通域名留在窗内（平台会多次跳转），其它链接交给系统浏览器
  win.webContents.setWindowOpenHandler(({ url: target }) => {
    if (CHAOXING_HOST_RE.test(target)) {
      setTimeout(() => {
        if (!win.isDestroyed()) void win.loadURL(target).catch(() => {});
      }, 0);
    } else {
      const external = externalHttpUrl(target);
      if (external) shell.openExternal(external).catch(() => {});
    }
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, target) => {
    if (CHAOXING_HOST_RE.test(target)) return;
    event.preventDefault();
    const external = externalHttpUrl(target);
    if (external) shell.openExternal(external).catch(() => {});
  });
  win.webContents.on("will-redirect", (event, target) => {
    if (!CHAOXING_HOST_RE.test(target)) event.preventDefault();
  });
  win.on("closed", () => {
    if (windows.get(key) === win) windows.delete(key);
    void ses.clearStorageData().catch(() => {});
  });

  win.revision = revision;
  windows.set(key, win);
  const injected = await injectChaoxingCookies(ses, payload?.cookies);
  if (win.isDestroyed()) return false;
  if (!injected) win.setTitle("学习通安全验证（请在页面内登录）");
  attachAnswerCapture(win, accountId, revision, notify);
  const start = CHAOXING_HOST_RE.test(url)
    ? url
    : "https://i.chaoxing.com/";
  try {
    await win.loadURL(start);
  } catch {
    if (!win.isDestroyed()) win.destroy();
    return false;
  }
  if (win.isDestroyed()) return false;
  win.show();
  win.focus();
  return true;
}

module.exports = { openVerifyWindow };
