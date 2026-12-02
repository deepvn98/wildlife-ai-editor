import type { ReactNode } from "react";
import { AudioLines, Bot, Check, Clapperboard, FileText, FolderOpen, Layers, ListVideo, LayoutDashboard, Library, ListChecks, Music, Plug, Send, Settings } from "lucide-react";
import { useApp, type Page } from "../stores/appStore";
import { StatusPill } from "../components/ui";
import ProjectToolbar from "../components/ProjectToolbar";
import { useT, type TKey } from "../i18n";

const NAV: { id: Page; key: TKey; icon: ReactNode }[] = [
  { id: "dashboard", key: "nav.dashboard", icon: <LayoutDashboard size={16} /> },
  { id: "projects", key: "nav.projects", icon: <FolderOpen size={16} /> },
  { id: "library", key: "nav.library", icon: <Library size={16} /> },
  { id: "segments", key: "nav.segments", icon: <Layers size={16} /> },
  { id: "plan", key: "nav.plan", icon: <ListVideo size={16} /> },
  { id: "music", key: "nav.music", icon: <Music size={16} /> },
  { id: "sfx", key: "nav.sfx", icon: <AudioLines size={16} /> },
  { id: "ai", key: "nav.ai", icon: <Bot size={16} /> },
  { id: "premiere", key: "nav.premiere", icon: <Plug size={16} /> },
  { id: "settings", key: "nav.settings", icon: <Settings size={16} /> },
];

// Pages that belong to the open project get the project toolbar (Music/SFX are shared, so they do not).
const PROJECT_PAGES: Page[] = ["dashboard", "library", "segments", "plan"];

function Sidebar() {
  const { page, go } = useApp();
  const t = useT();
  return (
    <nav className="flex w-[200px] shrink-0 flex-col gap-1 border-r border-line bg-panel p-3">
      {NAV.map((n) => (
        <button
          key={n.id}
          onClick={() => go(n.id)}
          aria-current={page === n.id ? "page" : undefined}
          className={`flex cursor-pointer items-center gap-3 rounded-lg border-0 px-3 py-2 text-left text-[13px] transition-colors ${
            page === n.id ? "bg-card2 text-fg" : "bg-transparent text-mute hover:bg-card hover:text-fg"
          }`}
        >
          {n.icon}
          {t(n.key)}
        </button>
      ))}
    </nav>
  );
}

function TopBar() {
  const { status, workspace, current } = useApp();
  const t = useT();
  return (
    <header className="flex h-[52px] shrink-0 items-center justify-between gap-4 border-b border-line bg-panel px-4">
      <div className="flex min-w-0 items-center gap-3">
        <Clapperboard size={18} className="text-accent" />
        <span className="text-[15px] font-semibold">Wildlife AI Editor</span>
        {workspace?.valid && (
          <span className="truncate text-mute" title={workspace.path ?? ""}>
            {workspace.name}
            {current && <> <span className="text-line">/</span> <span className="text-fg">{current.project.name}</span></>}
          </span>
        )}
      </div>
      <div className="flex items-center gap-2">
        <StatusPill label={t("top.backend")} state={status?.backend.state} detail={status?.backend.detail} />
        <StatusPill label={t("top.claude")} state={status?.claude.state} detail={status?.claude.detail} />
        <StatusPill label={t("top.premiere")} state={status?.premiere.state} detail={status?.premiere.detail} />
        {/* Every change is written to JSON immediately, so there is nothing pending to save. */}
        <span className="ml-2 inline-flex items-center gap-1 text-mute" title={t("top.savedHint")}>
          <Check size={14} className="text-ok" /> {t("top.saved")}
        </span>
      </div>
    </header>
  );
}

function AiPanel() {
  const t = useT();
  return (
    <aside className="flex w-[280px] shrink-0 flex-col gap-3 border-l border-line bg-panel p-3">
      <div className="flex items-center gap-2 text-[14px] font-semibold"><Bot size={16} className="text-accent" /> {t("ai.title")}</div>
      <div className="card p-3 text-mute">
        <div className="font-semibold text-fg">{t("ai.welcome")}</div>
        {t("ai.later")}
      </div>
      <div className="card flex items-center gap-2 p-3 text-mute"><ListChecks size={15} /> {t("ai.tasks")} <span className="ml-auto">{t("ai.none")}</span></div>
      <div className="card flex items-center gap-2 p-3 text-mute"><FileText size={15} /> {t("ai.plan")} <span className="ml-auto">{t("ai.none")}</span></div>
      <div className="mt-auto flex items-center gap-2 rounded-xl border border-line bg-bg px-3 py-2 opacity-60">
        <input disabled placeholder={t("ai.input")} className="min-w-0 flex-1 border-0 bg-transparent text-fg outline-none" />
        <Send size={15} />
      </div>
    </aside>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { toast, showToast, current, page } = useApp();
  const t = useT();
  return (
    <div className="flex h-full flex-col">
      <TopBar />
      <div className="flex min-h-0 flex-1">
        <Sidebar />
        <main className="min-w-0 flex-1 overflow-auto p-5">
          {current && PROJECT_PAGES.includes(page) && <ProjectToolbar />}
          {children}
        </main>
        <AiPanel />
      </div>
      {toast && (
        <div role="alert" className="fixed bottom-4 left-1/2 flex max-w-[80%] -translate-x-1/2 items-center gap-3 rounded-lg border border-err bg-card px-4 py-2 shadow-xl">
          <span>{toast}</span>
          <button className="btn" onClick={() => showToast(null)}>{t("common.dismiss")}</button>
        </div>
      )}
    </div>
  );
}
