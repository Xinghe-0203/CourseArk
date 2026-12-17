// 仅供打包验收使用。只操作本机界面和独立内存分区，不打开学习通页面。
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { injectChaoxingCookies, captureChaoxingCookies } = require("./session-cookies.cjs");

async function checkDesktop(main, session) {
  assert.equal(main.isVisible(), false);
  const result = await main.webContents.executeJavaScript(
    "(async () => {" +
    " const bridge = window.coursearkDesktop;" +
    " return Boolean(document.querySelector('#app .shell') && bridge &&" +
    "   await bridge.openMini() && await bridge.closeMini());" +
    "})()",
  );
  assert.equal(result, true, "Vue and the desktop IPC bridge should open and close a hidden mini window");
  const first = session.fromPartition("test-" + randomUUID());
  const second = session.fromPartition("test-" + randomUUID());
  try {
    const samples = [
      { name: "offline-test", domain: ".chaoxing.com", value: "sample", path: "/", secure: true, httpOnly: true },
      { name: "host-test", domain: "i.chaoxing.com", value: "local", path: "/" },
    ];
    assert.equal(await injectChaoxingCookies(first, samples), samples.length);
    const stored = await captureChaoxingCookies(first);
    assert.equal(stored.length, samples.length);
    assert.ok(stored.some((item) => item.name === "offline-test" && item.secure && item.httpOnly));
    assert.ok(stored.some((item) => item.name === "host-test" && item.domain === "i.chaoxing.com"));
    assert.equal((await captureChaoxingCookies(second)).length, 0);
  } finally {
    await Promise.all([first.clearStorageData(), second.clearStorageData()]);
  }
}

module.exports = { checkDesktop };
