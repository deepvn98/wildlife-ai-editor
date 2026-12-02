import { FolderPlus } from "lucide-react";
import { useApp } from "../stores/appStore";
import { EmptyState, PageHeader } from "../components/ui";
import SegmentsPanel from "../components/SegmentsPanel";
import SharedMediaCard from "../components/SharedMediaCard";
import { useT } from "../i18n";

export default function Dashboard() {
  const { current, projects, go, openProject, workspace, language } = useApp();
  const t = useT();
  const locale = language === "vi" ? "vi-VN" : "en-US";

  if (!current) {
    return (
      <>
        <PageHeader title={t("dash.title")} subtitle={workspace?.path ?? ""} />
        {projects.length === 0 ? (
          <EmptyState
            icon={<FolderPlus size={28} />}
            title={t("dash.noProjects")}
            text={t("dash.noProjectsText")}
            action={<button className="btn btn-primary" onClick={() => go("projects")}>{t("dash.create")}</button>}
          />
        ) : (
          <>
            <h2 className="mb-2 mt-0 text-[13px] font-semibold text-mute">{t("dash.recent")}</h2>
            <div className="grid grid-cols-2 gap-3">
              {projects.slice(0, 6).map((p) => (
                <button key={p.project_id} className="card cursor-pointer p-3 text-left text-fg hover:border-accent" onClick={() => openProject(p.project_id)}>
                  <div className="font-semibold">{p.name}</div>
                  <div className="text-mute">{t("dash.updated")} {p.updated_at ? new Date(p.updated_at).toLocaleString(locale) : "—"}</div>
                </button>
              ))}
            </div>
          </>
        )}
      </>
    );
  }

  const { project } = current;
  return (
    <>
      <PageHeader title={t("dash.overview")} />
      <div className="card mb-4 p-4">
        <div className="text-[11px] uppercase tracking-wider text-mute">{t("dash.current")}</div>
        <div className="text-[20px] font-semibold">{project.name}</div>
        <div className="text-mute">ID {project.project_id} · {t("dash.created")} {new Date(project.created_at).toLocaleDateString(locale)}</div>
      </div>
      <SegmentsPanel />
      <div className="grid grid-cols-2 gap-3">
        <SharedMediaCard kind="music" />
        <SharedMediaCard kind="sfx" />
      </div>
    </>
  );
}
