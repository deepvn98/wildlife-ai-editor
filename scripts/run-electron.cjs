// Launches Electron with ELECTRON_RUN_AS_NODE removed. VS Code (and Claude Code inside it)
// sets that variable, which makes electron.exe behave like plain Node and breaks require("electron").
const { spawn } = require("node:child_process");
const electron = require("electron");

const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;

const child = spawn(electron, ["."], { stdio: "inherit", env, windowsHide: false });
child.on("exit", (code) => process.exit(code ?? 0));
