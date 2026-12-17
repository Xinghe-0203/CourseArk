const assert = require("node:assert/strict");
const { test } = require("node:test");
const { EventEmitter } = require("node:events");
const { createWindowManager } = require("../src/window-manager.cjs");

const first = "http://127.0.0.1:8848";
const second = "http://127.0.0.1:8850";

function harness() {
  const windows = [];
  const partitions = [];
  const handlers = new Map();
  const notifications = [];
  let closed = 0;
  class Window extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.visible = false;
      this.closed = false;
      this.webContents = Object.assign(new EventEmitter(), {
        mainFrame: { url: "" },
        getURL: () => this.webContents.mainFrame.url,
        setWindowOpenHandler() {},
        session: options.webPreferences.session,
        send: (event, data) => notifications.push({ event, data }),
      });
      windows.push(this);
    }
    isDestroyed() { return this.closed; }
    isMinimized() { return false; }
    isVisible() { return this.visible; }
    setAlwaysOnTop() {}
    setTitle() {}
    show() { this.visible = true; }
    hide() { this.visible = false; }
    focus() {}
    async loadURL(url) {
      this.webContents.mainFrame.url = url;
      this.emit("ready-to-show");
    }
    destroy() {
      if (this.closed) return;
      this.closed = true;
      this.emit("closed");
    }
  }
  const manager = createWindowManager({
    BrowserWindow: Window,
    shell: { openExternal: async () => {} },
    ipcMain: { handle(name, callback) {
      assert.ok(!handlers.has(name), "duplicate handler " + name);
      handlers.set(name, callback);
    } },
    session: { fromPartition(name) {
      const cookies = [];
      const partition = {
        name,
        cookies: { set: async (item) => cookies.push(item), get: async () => cookies },
        clearStorageData: async () => { partition.cleared = true; cookies.length = 0; },
      };
      partitions.push(partition);
      return partition;
    } },
    onMainClosed: () => { closed++; },
  });
  function invoke(win, name, ...args) {
    const sender = win.webContents;
    return handlers.get(name)({ sender, senderFrame: sender.mainFrame }, ...args);
  }
  return { manager, windows, handlers, invoke, partitions, notifications, closed: () => closed };
}

test("重启服务仅切换后端地址，复用主窗口且监听器不累积", async () => {
  const { manager, windows, handlers, invoke } = harness();
  await manager.connect(first);
  const main = manager.main;
  const count = handlers.size;
  assert.equal(await invoke(main, "mini:open"), true);
  const panel = windows[1];
  assert.equal(panel.webContents.getURL(), first + "/#/mini");
  assert.equal(invoke(panel, "mini:close"), true);
  assert.equal(panel.isVisible(), false);
  manager.disconnect();
  assert.equal(panel.isDestroyed(), true);
  assert.equal(invoke(main, "mini:open"), false);
  await manager.connect(second);
  assert.equal(main, manager.main);
  assert.equal(handlers.size, count);
  assert.equal(main.webContents.listenerCount("will-navigate"), 1);
  assert.equal(await invoke(main, "mini:open"), true);
  assert.equal(windows[2].webContents.getURL(), second + "/#/mini");
  assert.equal(invoke(panel, "mini:close"), false);
  manager.disconnect();
});

test("主窗关闭时销毁隐藏子窗，触发退出", async () => {
  const { manager, windows, invoke, closed } = harness();
  await manager.connect(first);
  await invoke(manager.main, "mini:open");
  invoke(manager.main, "mini:close");
  manager.main.destroy();
  assert.equal(windows[1].isDestroyed(), true);
  assert.equal(manager.main, null);
  assert.equal(closed(), 1);
});

test("窗口命令只允许当前本机页面，验证窗与普通子窗使用不同的标识", async () => {
  const { manager, windows, invoke, handlers } = harness();
  await manager.connect(first);
  const main = manager.main;
  const sender = main.webContents;
  assert.equal(await invoke(main, "windows:open", "verify:profile"), false);
  assert.equal(handlers.get("mini:open")({ sender, senderFrame: { url: first } }), false);
  await invoke(main, "mini:open");
  assert.equal(invoke(windows[1], "verify:retain", []), false);
  sender.mainFrame.url = "https://example.invalid";
  assert.equal(invoke(main, "mini:open"), false);
  manager.disconnect();
});

test("验证窗按账号与版本隔离，清空账号时销毁对应临时会话", async () => {
  const { manager, windows, invoke, partitions, notifications } = harness();
  await manager.connect(first);
  const main = manager.main;
  const payload = { accountId: "profile", revision: "a".repeat(32),
    cookies: [{ name: "_uid", value: "123", domain: ".chaoxing.com", path: "/" }] };
  assert.equal(await invoke(main, "verify:open", { ...payload, revision: "" }), false);
  assert.equal(await invoke(main, "verify:open", payload), true);
  assert.equal(await invoke(main, "verify:open", payload), true);
  assert.equal(windows.length, 2);
  assert.equal(windows[1].options.webPreferences.preload, undefined);
  const revision = "b".repeat(32);
  assert.equal(await invoke(main, "verify:open", { ...payload, revision }), true);
  assert.equal(partitions[0].cleared, true);
  assert.ok(!partitions[1].name.startsWith("persist:"));
  assert.notEqual(partitions[0].name, partitions[1].name);
  const page = windows[2].webContents;
  const url = "https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew?courseId=c&classId=k&tId=t&id=i&enc=sample";
  page.emit("did-navigate", {}, url, 403);
  page.emit("did-navigate", {}, url, 200);
  page.emit("did-navigate", {}, url, 200);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(notifications.length, 1);
  assert.equal(notifications[0].data.revision, revision);
  assert.equal(notifications[0].data.accountId, "profile");
  invoke(main, "verify:retain", ["profile"]);
  assert.equal(windows[2].isDestroyed(), false);
  invoke(main, "verify:retain", []);
  assert.equal(windows[2].isDestroyed(), true);
  assert.equal(partitions[1].cleared, true);
});
