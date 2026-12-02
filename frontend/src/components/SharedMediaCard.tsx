import { useState } from "react";
import { AudioLines, ChevronDown, ChevronUp, FolderPlus, Music, TriangleAlert, X } from "lucide-react";
import { useApp } from "../stores/appStore";
import { useT } from "../i18n";
import type { SharedKind } from "../types/api";

const ICON = { music: <Music size={18} />, sfx: <AudioLines size={18} /> } as const;

/** Music / SFX folders. They belong to the workspace, so every project shares them. */
export default function SharedMediaCard({ kind, defaultOpen = false }: { kind: SharedKind; defaultOpen?: boolean }) {
  const { shared, addSharedFolders, removeShared } = useApp();
  const t = useT();
  const [open, setOpen] = useState(defaultOpen);
  const items = shared?.[kind] ?? [];

  return (
    <div className="card p-3">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 text-accent">{ICON[kind]}</span>
        <div className="min-w-0 flex-1">
          <div className="font-semibold">{t(`${kind}.title`)}</div>
          <div className="text-mute">{t(`${kind}.desc`)}</div>
          <div className={items.length ? "text-fg" : "text-mute"}>{items.length ? t("shared.count", { n: items.length }) : t("shared.none")}</div>
        </div>
        <button className="btn whitespace-nowrap" onClick={() => void addSharedFolders(kind)}><FolderPlus size={14} /> {t("shared.add")}</button>
      </div>

      {items.length > 0 && (
        <>
          <button className="mt-2 flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-accent" onClick={() => setOpen(!open)}>
            {open ? <ChevronUp size={14} /> : <ChevronDown size={14} />} {open ? t("shared.hide") : t("shared.show")}
          </button>
          {open && (
            <div className="mt-2 flex flex-col gap-1">
              {items.map((it) => (
                <div key={it.path} className={`flex items-center gap-2 rounded-lg bg-bg px-2 py-1 ${it.exists ? "" : "border border-err"}`}>
                  <div className="min-w-0 flex-1">
                    <div className={`break-all ${it.exists ? "text-mute" : "text-err"}`}>{it.path}</div>
                    {!it.exists && <div className="flex items-center gap-1 text-err"><TriangleAlert size={12} /> {t("common.missing")}</div>}
                  </div>
                  <button className="btn btn-danger" aria-label={`${t("common.remove")} ${it.path}`} onClick={() => void removeShared(kind, it.path)}><X size={13} /></button>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
