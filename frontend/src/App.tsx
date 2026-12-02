import { useEffect } from "react";
import { useApp } from "./stores/appStore";
import { AppShell } from "./layouts/AppShell";
import WorkspaceSetup from "./pages/WorkspaceSetup";
import Dashboard from "./pages/Dashboard";
import Projects from "./pages/Projects";
import Settings from "./pages/Settings";
import PremiereConnection from "./pages/PremiereConnection";
import PlanPage from "./pages/PlanPage";
import { AiWorkspace } from "./pages/Placeholders";
import { LibraryPage, SegmentsPage, SharedPage } from "./pages/MediaPages";
import { useT } from "./i18n";

export default function App() {
  const { boot, bootError, workspace, page, init, refreshStatus } = useApp();
  const t = useT();

  useEffect(() => { void init(); }, [init]);
  useEffect(() => {
    const timer = setInterval(() => void refreshStatus(), 3000);
    return () => clearInterval(timer);
  }, [refreshStatus]);

  if (boot === "loading") return <div className="flex h-full items-center justify-center text-mute">{t("boot.starting")}</div>;

  if (boot === "backend-down") {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3">
        <div className="text-[16px] font-semibold">{t("boot.down")}</div>
        <div className="max-w-lg text-center text-mute">{bootError}</div>
        <button className="btn btn-primary" onClick={() => void init()}>{t("boot.retry")}</button>
      </div>
    );
  }

  if (!workspace?.configured || !workspace.valid) return <WorkspaceSetup />;

  return (
    <AppShell>
      {page === "dashboard" && <Dashboard />}
      {page === "projects" && <Projects />}
      {page === "library" && <LibraryPage />}
      {page === "segments" && <SegmentsPage />}
      {page === "plan" && <PlanPage />}
      {page === "music" && <SharedPage kind="music" />}
      {page === "sfx" && <SharedPage kind="sfx" />}
      {page === "ai" && <AiWorkspace />}
      {page === "premiere" && <PremiereConnection />}
      {page === "settings" && <Settings />}
    </AppShell>
  );
}
