import { useState } from "react";
import { FolderCog, TriangleAlert } from "lucide-react";
import { useApp } from "../stores/appStore";
import { useT } from "../i18n";

export default function WorkspaceSetup() {
  const { workspace, selectWorkspace, busy } = useApp();
  const t = useT();
  const [path, setPath] = useState("");
  const [confirmedOneDrive, setConfirmed] = useState(false);
  const inOneDrive = /onedrive/i.test(path);
  const needsConfirm = inOneDrive && !confirmedOneDrive;

  async function browse() {
    const picked = await window.electronAPI?.selectFolders({ title: t("setup.dialog") });
    if (picked?.[0]) { setPath(picked[0]); setConfirmed(false); }
  }

  return (
    <div className="flex h-full items-center justify-center bg-bg p-6">
      <div className="card w-full max-w-xl p-8">
        <FolderCog size={30} className="text-accent" />
        <h1 className="mb-1 mt-3 text-[20px] font-semibold">
          {workspace?.configured ? t("setup.unavailable") : t("setup.welcome")}
        </h1>
        <p className="mt-0 text-mute">{workspace?.configured ? workspace.error : t("setup.intro")}</p>
        {workspace?.configured && workspace.path && (
          <p className="text-mute">{t("setup.previous")} <span className="text-fg">{workspace.path}</span></p>
        )}

        <label className="mb-1 mt-4 block text-mute" htmlFor="ws">{t("setup.label")}</label>
        <div className="flex gap-2">
          <input id="ws" className="input" value={path} onChange={(e) => { setPath(e.target.value); setConfirmed(false); }} placeholder="C:\Wildlife_AI_Workspace" />
          {window.electronAPI && <button className="btn whitespace-nowrap" onClick={browse}>{t("setup.browse")}</button>}
        </div>

        {inOneDrive && (
          <div className="mt-3 flex gap-2 rounded-lg border border-warn/50 bg-warn/10 p-3 text-warn">
            <TriangleAlert size={16} className="mt-0.5 shrink-0" />
            <span>{t("setup.onedrive")}</span>
          </div>
        )}

        <div className="mt-5 flex justify-end">
          <button
            className="btn btn-primary"
            disabled={busy || !path.trim()}
            onClick={() => (needsConfirm ? setConfirmed(true) : selectWorkspace(path.trim()))}
          >
            {needsConfirm ? t("setup.useOneDrive") : t("setup.use")}
          </button>
        </div>
      </div>
    </div>
  );
}
