const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("electronAPI", {
  getBackendInfo: () => ipcRenderer.invoke("backend:info"),
  selectFolders: (opts) => ipcRenderer.invoke("dialog:folders", opts),
  selectFile: (opts) => ipcRenderer.invoke("dialog:file", opts),
});
