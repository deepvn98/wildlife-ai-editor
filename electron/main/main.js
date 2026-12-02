const { app, BrowserWindow, ipcMain, dialog, shell } = require("electron");
const path = require("node:path");
const backend = require("./backend-manager");

const isDev = process.env.ELECTRON_DEV === "1";
let win = null;
let backendError = null;

if (!app.requestSingleInstanceLock()) app.quit();

async function createWindow() {
  win = new BrowserWindow({
    width: 1440,
    height: 860,
    minWidth: 1100,
    minHeight: 640,
    backgroundColor: "#0e1015",
    title: "Wildlife AI Editor",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "..", "preload", "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });
  if (isDev) await win.loadURL("http://localhost:5173");
  else await win.loadFile(path.join(__dirname, "..", "..", "dist", "index.html"));
}

ipcMain.handle("backend:info", () => {
  const info = backend.getInfo();
  return info ? { ...info, error: null } : { baseUrl: null, token: null, error: backendError };
});
// opts: { title?, defaultPath?, multi? }. Returns an array of paths, or null when cancelled.
ipcMain.handle("dialog:folders", async (_e, opts = {}) => {
  const r = await dialog.showOpenDialog(win, {
    title: opts.title || "Select folder",
    defaultPath: opts.defaultPath || undefined,
    properties: ["openDirectory", "createDirectory", ...(opts.multi ? ["multiSelections"] : [])],
  });
  return r.canceled || !r.filePaths.length ? null : r.filePaths;
});
// opts: { title?, defaultPath?, filters? }. Returns one path, or null when cancelled.
ipcMain.handle("dialog:file", async (_e, opts = {}) => {
  const r = await dialog.showOpenDialog(win, {
    title: opts.title,
    defaultPath: opts.defaultPath || undefined,
    filters: opts.filters,
    properties: ["openFile"],
  });
  return r.canceled ? null : r.filePaths[0];
});

app.whenReady().then(async () => {
  try {
    await backend.start();
  } catch (e) {
    backendError = String(e.message || e);
    console.error("Backend failed to start:", backendError);
  }
  await createWindow();
});

let quitting = false;
app.on("before-quit", (e) => {
  if (quitting) return;
  quitting = true;
  e.preventDefault();
  backend.stop().finally(() => app.quit());
});
app.on("window-all-closed", () => app.quit());
