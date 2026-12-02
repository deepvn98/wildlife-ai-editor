import { useCallback, useEffect, useState } from "react";
import { AudioLines, CircleAlert, FolderOpen } from "lucide-react";
import { api } from "../services/api";
import { useT } from "../i18n";
import type { SfxSettingsInfo } from "../types/api";

/** The SFX library: ONE folder on this machine, shared by every project. All its sub-folders are used (music folders are skipped). */
export default function SfxLibraryCard() {
  const t = useT();
  const [info, setInfo] = useState<SfxSettingsInfo | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setInfo(await api.sfxSettings()); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function pick() {
    const picker = window.electronAPI;
    if (!picker) return setErr(t("common.desktopOnly"));
    const start = info?.library_path ?? undefined;
    const folders = await picker.selectFolders({ title: t("lib.dialog"), defaultPath: start, multi: false });
    if (!folders || folders.length === 0) return;
    setErr(null);
    try { setInfo(await api.sfxSettingsUpdate(folders[0])); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  }

  const path = info?.library_path;
  const missing = info?.problems.some((p) => p.code === "sfx_library_missing");
  return (
    <div className="card p-3">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 text-accent"><AudioLines size={18} /></span>
        <div className="min-w-0 flex-1">
          <div className="font-semibold">{t("lib.title")}</div>
          <div className="text-mute">{t("lib.desc")}</div>
          <div className={path && !missing ? "break-all text-fg" : "text-warn"}>{path && !missing ? path : t("lib.none")}</div>
        </div>
        <button className="btn whitespace-nowrap" onClick={() => void pick()}><FolderOpen size={14} /> {path ? t("lib.change") : t("lib.choose")}</button>
      </div>
      {err && <div role="alert" className="mt-2 flex items-start gap-2 text-err"><CircleAlert size={15} className="mt-0.5 shrink-0" /><span className="break-words">{err}</span></div>}
    </div>
  );
}
