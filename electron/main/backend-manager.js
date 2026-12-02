// Starts/stops the Python backend as a child process of Electron.
const { spawn, execFile } = require("node:child_process");
const net = require("node:net");
const path = require("node:path");
const crypto = require("node:crypto");
const fs = require("node:fs");

const BACKEND_DIR = path.join(__dirname, "..", "..", "backend");

let child = null;
let info = null; // { baseUrl, token }

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function pythonExe() {
  const venv = path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe");
  return fs.existsSync(venv) ? venv : "python";
}

async function waitHealthy(baseUrl, token, timeoutMs = 20000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (!child || child.exitCode !== null) throw new Error("Backend process exited during startup.");
    try {
      const r = await fetch(`${baseUrl}/api/v1/health`, { headers: { "x-wae-token": token } });
      if (r.ok) return;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("Backend did not become healthy in time.");
}

async function start() {
  if (info) return info;
  const port = await freePort();
  const token = crypto.randomBytes(24).toString("hex");
  child = spawn(
    pythonExe(),
    ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(port), "--log-level", "warning"],
    { cwd: BACKEND_DIR, env: { ...process.env, WAE_TOKEN: token, PYTHONUNBUFFERED: "1" }, windowsHide: true },
  );
  child.stdout.on("data", (d) => process.stdout.write(`[backend] ${d}`));
  child.stderr.on("data", (d) => process.stderr.write(`[backend] ${d}`));
  child.on("exit", (code) => {
    console.log(`[backend] exited with code ${code}`);
    child = null;
  });
  const baseUrl = `http://127.0.0.1:${port}`;
  await waitHealthy(baseUrl, token);
  info = { baseUrl, token };
  publishBridgeInfo(port, token);
  return info;
}

// The Premiere panel (a separate process inside Premiere) finds the backend through this file.
// It lives in the per-user %APPDATA% folder, which web pages cannot read.
function bridgeFile() {
  return path.join(process.env.APPDATA || "", "WildlifeAIEditor", "bridge.json");
}
function publishBridgeInfo(port, token) {
  try {
    fs.mkdirSync(path.dirname(bridgeFile()), { recursive: true });
    fs.writeFileSync(bridgeFile(), JSON.stringify({ port, token, pid: process.pid }));
  } catch (e) {
    console.error("Could not write bridge.json:", e.message);
  }
}
function removeBridgeInfo() {
  try {
    fs.unlinkSync(bridgeFile());
  } catch {
    /* already gone */
  }
}

function stop() {
  removeBridgeInfo();
  return new Promise((resolve) => {
    if (!child || child.exitCode !== null) return resolve();
    const pid = child.pid;
    // /T kills the whole tree so no orphan Python processes survive on Windows.
    execFile("taskkill", ["/pid", String(pid), "/T", "/F"], () => resolve());
  });
}

module.exports = { start, stop, getInfo: () => info };
