import { useState } from "react";
import { FolderPlus, Pencil, Trash2 } from "lucide-react";
import { useApp } from "../stores/appStore";
import { EmptyState, PageHeader } from "../components/ui";
import { useT } from "../i18n";

export default function Projects() {
  const { projects, current, createProject, openProject, renameProject, deleteProject, busy, language } = useApp();
  const t = useT();
  const locale = language === "vi" ? "vi-VN" : "en-US";
  const [name, setName] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  async function create() {
    const n = name.trim();
    if (!n) return;
    await createProject(n);
    setName("");
  }

  return (
    <>
      <PageHeader title={t("proj.title")} subtitle={t("proj.sub")} />
      <div className="mb-4 flex gap-2">
        <input className="input" placeholder={t("proj.placeholder")} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} />
        <button className="btn btn-primary whitespace-nowrap" disabled={busy || !name.trim()} onClick={create}><FolderPlus size={15} /> {t("proj.create")}</button>
      </div>

      {projects.length === 0 ? (
        <EmptyState icon={<FolderPlus size={28} />} title={t("proj.none")} text={t("proj.noneText")} />
      ) : (
        <div className="flex flex-col gap-2">
          {projects.map((p) => {
            const active = current?.project.project_id === p.project_id;
            const corrupt = p.status === "corrupt";
            return (
              <div key={p.project_id} className={`card flex items-center gap-3 p-3 ${active ? "border-accent" : ""}`}>
                <div className="min-w-0 flex-1">
                  {editing === p.project_id ? (
                    <input
                      autoFocus className="input" value={draft} maxLength={120}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={async (e) => {
                        if (e.key === "Escape") setEditing(null);
                        if (e.key === "Enter" && draft.trim()) { await renameProject(p.project_id, draft.trim()); setEditing(null); }
                      }}
                      onBlur={() => setEditing(null)}
                    />
                  ) : (
                    <>
                      <div className="truncate font-semibold">{p.name}{active && <span className="ml-2 text-[11px] text-accent">{t("proj.opened")}</span>}</div>
                      <div className={corrupt ? "text-err" : "text-mute"}>
                        {corrupt ? t("proj.unreadable", { err: p.error ?? "" }) : t("proj.updated", { date: new Date(p.updated_at).toLocaleString(locale) })}
                      </div>
                    </>
                  )}
                </div>
                <button className="btn" disabled={corrupt} onClick={() => openProject(p.project_id)}>{t("proj.open")}</button>
                <button className="btn" aria-label={t("proj.rename", { name: p.name })} disabled={corrupt} onClick={() => { setEditing(p.project_id); setDraft(p.name); }}><Pencil size={14} /></button>
                <button
                  className="btn btn-danger" aria-label={t("proj.delete", { name: p.name })}
                  onClick={() => confirm(t("proj.confirmDelete", { name: p.name })) && deleteProject(p.project_id)}
                ><Trash2 size={14} /></button>
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}
