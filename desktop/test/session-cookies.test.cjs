const { test } = require("node:test");
const assert = require("node:assert/strict");
const { injectChaoxingCookies, captureChaoxingCookies } = require("../src/session-cookies.cjs");
const { isExamPage } = require("../src/navigation-policy.cjs");

test("验证窗使用 Electron 的 cookies API 并保留单主机限制", async () => {
  const assigned = [];
  const ses = { cookies: { set: async (item) => assigned.push(item) } };
  const expires = Math.ceil(Date.now() / 1000) + 600;
  const value = {
    name: "example", value: "sample", domain: ".chaoxing.com",
    path: "/", secure: true, httpOnly: true, sameSite: "None", expires,
  };
  const only = { name: "_uid", value: "123", domain: "i.chaoxing.com", path: "/course" };
  assert.equal(await injectChaoxingCookies(ses, [value, only]), 2);
  assert.deepEqual(assigned, [
    {
      url: "https://chaoxing.com/", name: "example", value: "sample", domain: ".chaoxing.com",
      path: "/", secure: true, httpOnly: true, sameSite: "no_restriction", expirationDate: expires,
    },
    { url: "https://i.chaoxing.com/course", name: "_uid", value: "123", path: "/course" },
  ]);
});

test("会话过滤无效域名、过期字段和无效值，隔离单条写入失败", async () => {
  const names = [];
  const ses = { cookies: { set: async ({ name }) => {
    if (name === "rejected") throw new Error("mock failure");
    names.push(name);
  } } };
  const item = { name: "invalid", value: "sample", domain: ".chaoxing.com" };
  const count = await injectChaoxingCookies(ses, [
    null, {}, { ...item, domain: "notchaoxing.com" }, { ...item, domain: ".chaoxing.com.example.org" },
    { ...item, expires: 1 }, { ...item, value: 3 }, { ...item, path: "relative" },
    { ...item, expires: "invalid" }, { ...item, name: "rejected" }, { ...item, name: "last" },
  ]);
  assert.equal(count, 1);
  assert.deepEqual(names, ["last"]);
  assert.equal(await injectChaoxingCookies(ses, null), 0);
});

test("回传会话只含受信任域名和白名单字段", async () => {
  const cookie = {
    name: "_uid", value: "123", domain: ".chaoxing.com", path: "/", httpOnly: true, sameSite: "lax",
    expirationDate: 1234567890, secure: true, other: "discard",
  };
  const ses = { cookies: { get: async () => [cookie, { ...cookie, domain: "unrelated.invalid" }] } };
  assert.deepEqual(await captureChaoxingCookies(ses), [{
    name: "_uid", value: "123", domain: ".chaoxing.com", path: "/", httpOnly: true,
    secure: true, sameSite: "Lax", expires: 1234567890,
  }]);
});

test("验证窗只识别完整的考试页链接", () => {
  const base = "https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew";
  const url = base + "?courseId=c&classId=k&tId=t&id=i&enc=sample";
  assert.equal(isExamPage(url), true);
  for (const invalid of [null, "", base, url.replace("https:", "http:"),
    url.replace(".com", ".com.other.invalid"), url.replace("mooc1.", "user@mooc1."),
    url.replace("&enc=sample", ""), url.replace("classId=k", "classId="),
    url + "&classId=other", url.replace("reVersionTestStartNew", "doHomeWorkNew")]) {
    assert.equal(isExamPage(invalid), false);
  }
});
