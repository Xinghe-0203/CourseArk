// 比较源码与打包结果，阻止陈旧页面、缺失模块或运行期数据混入发布包。
const assert = require("node:assert/strict");
const asar = require("@electron/asar");
const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");

function walk(root, relative = "") {
  const files = [];
  for (const entry of fs.readdirSync(path.join(root, relative), { withFileTypes: true })) {
    const name = relative ? relative + "/" + entry.name : entry.name;
    if (entry.isDirectory()) files.push(...walk(root, name));
    else {
      assert.ok(entry.isFile(), "Unexpected entry " + name);
      files.push(name);
    }
  }
  return files;
}

function checksum(file) {
  return createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}

function verifyResources(resources, root = path.resolve(__dirname, "../..")) {
  const expected = ["run.py"];
  for (const dir of ["app", "worker", "courseark"]) {
    expected.push(...walk(root, dir).filter((name) => name.endsWith(".py")));
  }
  expected.push(...walk(root, "courseark/resources").filter((name) => /\.(bin|json|md|txt)$/.test(name)));
  expected.push(...walk(root, "webui_static/vue"));
  const runtime = path.join(resources, "app-runtime");
  assert.deepEqual(walk(runtime).sort(), expected.sort(), "Packaged runtime has missing or unexpected files");
  for (const name of expected) {
    assert.equal(checksum(path.join(runtime, name)), checksum(path.join(root, name)), "Outdated " + name);
  }
  assert.equal(checksum(path.join(resources, "LICENSE")), checksum(path.join(root, "LICENSE")));
  return expected.length;
}

function verifyArchive(archive, desktopRoot) {
  const expected = ["assets/icon.ico", ...walk(desktopRoot, "src").filter((name) => name.endsWith(".cjs"))];
  const entries = asar.listPackage(archive)
    .map((name) => name.split(path.sep).filter(Boolean).join("/"))
    .filter((name) => !asar.statFile(archive, name).files);
  assert.deepEqual(entries.sort(), [...expected, "package.json"].sort(), "Unexpected desktop archive contents");
  for (const name of expected) {
    const packaged = createHash("sha256").update(asar.extractFile(archive, name)).digest("hex");
    assert.equal(packaged, checksum(path.join(desktopRoot, name)), "Stale archive entry " + name);
  }
  const source = JSON.parse(fs.readFileSync(path.join(desktopRoot, "package.json"), "utf8"));
  const manifest = JSON.parse(asar.extractFile(archive, "package.json").toString("utf8"));
  for (const key of ["name", "version", "main"]) {
    assert.equal(manifest[key], source[key], "Unexpected desktop manifest field " + key);
  }
  return entries.length;
}

function verifyPython(destination, staging) {
  const expected = walk(staging).filter((name) => !/(^|\/)__pycache__\/|\.py[co]$/i.test(name));
  assert.ok(expected.includes("python.exe"), "Staged embedded interpreter is missing");
  assert.deepEqual(walk(destination).sort(), expected.sort(), "Unexpected or missing embedded Python files");
  for (const name of expected) {
    assert.equal(checksum(path.join(destination, name)), checksum(path.join(staging, name)), "Stale Python file " + name);
  }
  return expected.length;
}

function verifyBundle(resources, root = path.resolve(__dirname, "../..")) {
  const desktop = path.join(root, "desktop");
  return {
    runtime: verifyResources(resources, root),
    archive: verifyArchive(path.join(resources, "app.asar"), desktop),
    python: verifyPython(path.join(resources, "python"), path.join(desktop, "build/python")),
  };
}

if (require.main === module) {
  const directory = process.argv[2] || path.join(__dirname, "../dist/win-unpacked/resources");
  console.log("Verified package contents:", verifyBundle(directory));
}

module.exports = { verifyArchive, verifyBundle, verifyPython, verifyResources };
