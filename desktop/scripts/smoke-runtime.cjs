const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { selectLoopbackPort, startBackend, stopBackend } = require("../src/server-manager.cjs");

// 即使从开发环境继承了迁移目录，也只使用本次验收生成的空白资料。
process.env.AUTOCXWEBUI_DISABLE_AUTO_SYNC = "1";
delete process.env.AUTOCXWEBUI_SOURCE_CLI_DIR;

function smokeWorker(pythonPath, appRoot, dataDir) {
  const controlPath = path.join(dataDir, "control.json");
  fs.writeFileSync(controlPath, JSON.stringify({ command: "stop", version: 1 }));
  const job = {
    task_id: "offline", username: "offline", password: "smoke-secret",
    feature: "course_all", control_path: controlPath, log_dir: dataDir,
  };
  const result = spawnSync(pythonPath, ["-B", path.join(appRoot, "worker", "__main__.py"), "task"], {
    cwd: dataDir,
    input: JSON.stringify(job),
    encoding: "utf8",
    windowsHide: true,
    timeout: 20_000,
    env: { ...process.env, PYTHONIOENCODING: "utf-8", AUTOCXWEBUI_DATA_DIR: dataDir },
  });
  assert.ifError(result.error);
  assert.doesNotMatch(result.stdout + result.stderr, /smoke-secret/);
  assert.equal(result.status, 3, result.stderr || result.stdout);
  const events = result.stdout.trim().split(/\r?\n/).map((line) => JSON.parse(line).event);
  assert.ok(events.includes("task_stopped"));
  assert.ok(!events.includes("login_started"), "Stopped jobs cannot start a network login");
  assert.doesNotMatch(fs.readFileSync(path.join(dataDir, "offline.log"), "utf8"), /smoke-secret/);
  console.log("Offline worker started with the embedded Python and stopped before login.");
}

async function main() {
  const desktopRoot = path.resolve(__dirname, "..");
  const resources = process.argv[2] && path.resolve(process.argv[2]);
  const repoRoot = resources ? path.join(resources, "app-runtime") : path.resolve(desktopRoot, "..");
  const pythonPath = path.join(resources || path.join(desktopRoot, "build"), "python", "python.exe");
  if (!fs.existsSync(pythonPath)) {
    throw new Error(`Packaged Python runtime is missing: ${pythonPath}`);
  }

  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "autocxwebui-electron-smoke-"));
  const shutdownToken = randomBytes(32).toString("hex");
  let backend;
  try {
    smokeWorker(pythonPath, repoRoot, dataDir);
    backend = await startBackend({
      pythonPath,
      appRoot: repoRoot,
      dataDir,
      port: await selectLoopbackPort(),
      shutdownToken,
      timeoutMs: 30_000,
    });

    const page = await fetch(backend.baseUrl);
    assert.equal(page.ok, true, "FastAPI should serve the Vue entry page");
    assert.match(await page.text(), /id=["']app["']/i);

    const health = await fetch(`${backend.baseUrl}/api/health`).then((response) => response.json());
    assert.equal(health.ok, true);
    assert.ok(health.schema_version >= 4);
    assert.equal(health.worker_runner, true);
    assert.equal(path.resolve(health.data_dir), path.resolve(dataDir));

    for (const endpoint of ["/api/overview", "/api/accounts", "/api/settings", "/api/question-bank/stats"]) {
      const response = await fetch(`${backend.baseUrl}${endpoint}`);
      assert.equal(response.ok, true, `${endpoint} should respond successfully`);
      await response.json();
    }
    const createdAccount = await fetch(`${backend.baseUrl}/api/accounts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: "13800000000", password: "smoke-only" }),
    });
    assert.equal(createdAccount.status, 201);
    assert.equal((await createdAccount.json()).username, "13800000000");
    console.log("Embedded Python backend and Vue static page are healthy.");
  } finally {
    if (backend) {
      await stopBackend({
        child: backend.child,
        baseUrl: backend.baseUrl,
        shutdownToken,
        graceMs: 15_000,
      });
    }
    fs.rmSync(dataDir, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error.stack || error.message || String(error));
  process.exitCode = 1;
});
