const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const asar = require("@electron/asar");
const { verifyArchive, verifyPython } = require("../scripts/verify-resources.cjs");

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "courseark-integrity-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test("ASAR 校验检测陈旧的主进程代码和版本不一致", async (t) => {
  const dir = fixture(t);
  const root = path.join(dir, "desktop");
  const archive = path.join(dir, "app.asar");
  const manifest = { name: "courseark", version: "1.0.0", main: "src/main.cjs" };
  fs.mkdirSync(path.join(root, "src"), { recursive: true });
  fs.mkdirSync(path.join(root, "assets"));
  fs.writeFileSync(path.join(root, "package.json"), JSON.stringify(manifest));
  fs.writeFileSync(path.join(root, "src/main.cjs"), "const version = 1;");
  fs.writeFileSync(path.join(root, "assets/icon.ico"), "icon");
  await asar.createPackage(root, archive);
  assert.equal(verifyArchive(archive, root), 3);
  fs.writeFileSync(path.join(root, "package.json"), JSON.stringify({ ...manifest, version: "1.0.1" }));
  assert.throws(() => verifyArchive(archive, root), /manifest field version/);
  fs.writeFileSync(path.join(root, "src/main.cjs"), "const version = 2;");
  assert.throws(() => verifyArchive(archive, root), /Stale archive entry/);
});

test("内嵌解释器校验排除暂存缓存，拒绝丢失、修改或意外打包的文件", (t) => {
  const dir = fixture(t);
  const staging = path.join(dir, "staged");
  const packaged = path.join(dir, "packaged");
  fs.mkdirSync(path.join(staging, "__pycache__"), { recursive: true });
  fs.mkdirSync(packaged);
  fs.writeFileSync(path.join(staging, "__pycache__", "sample.pyc"), "cache");
  fs.writeFileSync(path.join(staging, "python.exe"), "example");
  assert.throws(() => verifyPython(packaged, staging), /missing embedded/);
  fs.writeFileSync(path.join(packaged, "python.exe"), "wrong");
  assert.throws(() => verifyPython(packaged, staging), /Stale Python/);
  fs.writeFileSync(path.join(packaged, "python.exe"), "example");
  assert.equal(verifyPython(packaged, staging), 1);
  fs.writeFileSync(path.join(packaged, "sample.pyc"), "cache");
  assert.throws(() => verifyPython(packaged, staging), /Unexpected/);
});
