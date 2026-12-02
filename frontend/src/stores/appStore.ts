import { create } from "zustand";
import { ApiError, api, initApi } from "../services/api";
import { translate, type Key } from "../i18n/dict";
import { loadLanguage, saveLanguage, type Lang } from "../i18n/storage";
import type {
  BuildPreflight, DialogKind, FootageKind, PartTranscriptStatus, PipelineStatus, TaskInfo, ProjectDetail, ProjectMediaStatus, ProjectSummary, SharedKind, SharedMediaStatus, SystemStatus, WorkspaceInfo,
} from "../types/api";

export type Page = "dashboard" | "projects" | "library" | "segments" | "plan" | "music" | "sfx" | "ai" | "premiere" | "settings";
type Boot = "loading" | "backend-down" | "ready";

export interface SaveResult { ok: boolean; code: string; message?: string; details?: Record<string, unknown> | null }

interface AppState {
  boot: Boot;
  bootError: string | null;
  status: SystemStatus | null;
  workspace: WorkspaceInfo | null;
  projects: ProjectSummary[];
  current: ProjectDetail | null;
  media: ProjectMediaStatus | null;
  shared: SharedMediaStatus | null;
  language: Lang;
  saving: boolean;
  saveResult: SaveResult | null;
  preflight: BuildPreflight | null;
  preflightLoading: boolean;
  preflightError: string | null;
  transcripts: PartTranscriptStatus[];
  pipeline: PipelineStatus | null;
  task: TaskInfo | null;
  page: Page;
  busy: boolean;
  toast: string | null;

  init: () => Promise<void>;
  refreshStatus: () => Promise<void>;
  go: (p: Page) => void;
  selectWorkspace: (path: string) => Promise<boolean>;
  refreshProjects: () => Promise<void>;
  createProject: (name: string) => Promise<void>;
  openProject: (id: string) => Promise<void>;
  renameProject: (id: string, name: string) => Promise<void>;
  deleteProject: (id: string) => Promise<void>;
  closeProject: () => void;
  setLanguage: (l: Lang) => void;
  saveProject: () => Promise<void>;
  runPreflight: () => Promise<void>;
  startBuild: () => Promise<void>;
  loadTranscripts: () => Promise<void>;
  loadPipeline: () => Promise<void>;
  runPipeline: (forceStage?: string) => Promise<void>;
  cancelTask: () => Promise<void>;
  showToast: (m: string | null) => void;

  loadMedia: () => Promise<void>;
  loadShared: () => Promise<void>;
  addSegments: () => Promise<void>;
  pickVoice: (segmentId: string) => Promise<void>;
  removeSegment: (segmentId: string) => Promise<void>;
  addSource: (segmentId: string) => Promise<void>;
  pickSource: (segmentId: string, kind: FootageKind, replaceId?: string) => Promise<void>;
  setSourceKind: (segmentId: string, sourceId: string, kind: FootageKind) => Promise<void>;
  removeSource: (segmentId: string, sourceId: string) => Promise<void>;
  setOverride: (segmentId: string, sourceId: string, path: string, kind: FootageKind | null) => Promise<void>;
  saveClimax: (segmentId: string, description: string, from: number | null, to: number | null, fromText: string, toText: string) => Promise<void>;
  switchToMilestone2: () => Promise<void>;
  confirmClimax: (segmentId: string) => Promise<void>;
  confirmOwnOrder: (segmentId: string) => Promise<void>;
  reorderSegments: (ids: string[]) => Promise<void>;
  addSharedFolders: (kind: SharedKind) => Promise<void>;
  removeShared: (kind: SharedKind, path: string) => Promise<void>;
}

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));
const baseName = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p;

export const useApp = create<AppState>((set, get) => {
  const tr = (key: Key, vars?: Record<string, string | number>) => translate(get().language, key, vars);
  const projectId = () => get().current?.project.project_id;

  /** Folder where the next file dialog should open (parent of the last pick, remembered by the backend). */
  async function dialogDir(kind: DialogKind, pid?: string): Promise<string | undefined> {
    try {
      return (await api.dialogDir(kind, pid)).path ?? undefined;
    } catch {
      return undefined;
    }
  }

  /** Runs a media change, then refreshes everything that shows it. */
  async function applyMedia(pid: string, call: () => Promise<ProjectMediaStatus>) {
    const media = await call();
    set({ media });
    set({ current: await api.getProject(pid) });
    await get().refreshProjects();
  }

  const isActive = (t: TaskInfo | null) => !!t && (t.state === "queued" || t.state === "running");
  let polling = false;
  /** Follows a background task until it ends, then refreshes what it produced. */
  async function pollTask(taskId: string) {
    if (polling) return;
    polling = true;
    try {
      for (;;) {
        const t = await api.task(taskId);
        set({ task: t });
        await get().loadPipeline();
        if (!isActive(t)) break;
        await new Promise((r) => setTimeout(r, 800));
      }
    } catch (e) {
      set({ toast: msg(e) });
    } finally {
      polling = false;
      await get().loadPipeline();
      await get().loadTranscripts();
    }
  }

  async function guarded(fn: () => Promise<void>) {
    try {
      await fn();
    } catch (e) {
      set({ toast: msg(e) });
    }
  }

  return {
    boot: "loading",
    bootError: null,
    status: null,
    workspace: null,
    projects: [],
    current: null,
    media: null,
    shared: null,
    language: loadLanguage(),
    saving: false,
    saveResult: null,
    preflight: null,
    preflightLoading: false,
    preflightError: null,
    transcripts: [],
    pipeline: null,
    task: null,
    page: "dashboard",
    busy: false,
    toast: null,

    showToast: (m) => set({ toast: m }),
    go: (page) => set({ page }),

    init: async () => {
      set({ boot: "loading", bootError: null });
      const startErr = await initApi();
      if (startErr) return set({ boot: "backend-down", bootError: startErr });
      try {
        const workspace = await api.workspace();
        set({ workspace, boot: "ready" });
        await get().refreshStatus();
        if (workspace.valid) {
          await get().refreshProjects();
          await get().loadShared();
        }
      } catch (e) {
        set({ boot: "backend-down", bootError: msg(e) });
      }
    },

    refreshStatus: async () => {
      try {
        set({ status: await api.status() });
      } catch {
        // backend vanished after startup
        set((s) => ({ status: s.status ? { ...s.status, backend: { state: "offline", detail: "Backend not responding" } } : null }));
      }
    },

    selectWorkspace: async (path) => {
      set({ busy: true });
      try {
        const workspace = await api.selectWorkspace(path);
        set({ workspace, current: null, media: null, shared: null, page: "dashboard" });
        await get().refreshStatus();
        await get().refreshProjects();
        await get().loadShared();
        return true;
      } catch (e) {
        set({ toast: msg(e) });
        return false;
      } finally {
        set({ busy: false });
      }
    },

    refreshProjects: async () => {
      try {
        set({ projects: await api.projects() });
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    createProject: async (name) => {
      set({ busy: true });
      try {
        const d = await api.createProject(name);
        set({ current: d, media: null, saveResult: null, preflight: null, transcripts: [], pipeline: null, task: null, page: "dashboard" });
        await get().refreshProjects();
        await get().loadMedia();
      } catch (e) {
        set({ toast: msg(e) });
      } finally {
        set({ busy: false });
      }
    },

    openProject: async (id) => {
      try {
        set({ current: await api.getProject(id), media: null, saveResult: null, preflight: null, transcripts: [], pipeline: null, task: null, page: "dashboard" });
        await get().loadMedia();
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    renameProject: async (id, name) => {
      try {
        const d = await api.renameProject(id, name);
        if (get().current?.project.project_id === id) set({ current: d });
        await get().refreshProjects();
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    deleteProject: async (id) => {
      try {
        await api.deleteProject(id);
        if (get().current?.project.project_id === id) set({ current: null, media: null });
        await get().refreshProjects();
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    closeProject: () => set({ current: null, media: null }),

    setLanguage: (language) => {
      saveLanguage(language);
      set({ language });
    },

    saveProject: async () => {
      const id = projectId();
      if (!id || get().saving) return;
      set({ saving: true, saveResult: null });
      try {
        await api.saveProject(id); // validates the inputs and saves; Premiere is not involved
        set({ saveResult: { ok: true, code: "saved" } });
        set({ current: await api.getProject(id) });
        await get().refreshProjects();
      } catch (e) {
        const err = e instanceof ApiError ? e : null;
        set({ saveResult: { ok: false, code: err?.code ?? "error", message: msg(e), details: err?.details } });
      } finally {
        set({ saving: false });
      }
    },

    // Step 1 of the editing skill: read the saved project and test every tool it needs.
    runPreflight: async () => {
      const id = projectId();
      if (!id) return;
      set({ preflightLoading: true, preflightError: null });
      try {
        set({ preflight: await api.buildPreflight(id) });
        await get().loadTranscripts();
      } catch (e) {
        set({ preflight: null, preflightError: msg(e) });
      } finally {
        set({ preflightLoading: false });
      }
    },

    loadTranscripts: async () => {
      const id = projectId();
      if (!id) return;
      try {
        set({ transcripts: await api.transcripts(id) });
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    loadPipeline: async () => {
      const id = projectId();
      if (!id) return;
      try {
        const st = await api.pipeline(id);
        set({ pipeline: st });
        if (st.running_task && !polling && !isActive(get().task)) {
          set({ task: st.running_task }); // a run is already in progress (e.g. the page was reopened): follow it
          void pollTask(st.running_task.id);
        }
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    // Runs every stage that is not up to date, stopping at the first failure. Also used for "run again from this step".
    runPipeline: async (forceStage) => {
      const id = projectId();
      if (!id || isActive(get().task)) return;
      try {
        const task = await api.runPipeline(id, forceStage);
        set({ task });
        void pollTask(task.id);
      } catch (e) {
        set({ task: null, toast: msg(e) });
      }
    },

    cancelTask: async () => {
      const t = get().task;
      if (!t || !isActive(t)) return;
      try {
        set({ task: await api.cancelTask(t.id) });
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    startBuild: async () => {
      if (!projectId()) return;
      set({ page: "plan" });
      void get().runPreflight();
      await get().runPipeline();
    },

    // ---------------- media ----------------
    loadMedia: async () => {
      const id = projectId();
      if (!id) return;
      await guarded(async () => set({ media: await api.media(id) }));
    },

    loadShared: async () => {
      await guarded(async () => set({ shared: await api.shared() }));
    },

    addSegments: async () => {
      const pid = projectId();
      if (!pid) return;
      const picker = window.electronAPI;
      if (!picker) return set({ toast: tr("common.desktopOnly") });

      const folders = await picker.selectFolders({ title: tr("seg.pickFolder"), defaultPath: await dialogDir("footage", pid), multi: true });
      if (!folders) return;

      const skipped: string[] = [];
      for (const folder of folders) {
        const name = baseName(folder);
        let suggestion: string | null = null;
        try {
          suggestion = (await api.suggestVoice(pid, folder)).path;
        } catch {
          /* no suggestion: fall back to the remembered voice folder */
        }
        // A suggested file is passed as defaultPath, so the dialog opens on it already selected: Enter confirms it.
        const voice = await picker.selectFile({
          title: tr("seg.pickVoiceFor", { name }),
          defaultPath: suggestion ?? (await dialogDir("voice", pid)),
          filters: [{ name: tr("seg.audioFilter"), extensions: ["mp3", "wav"] }],
        });
        try {
          await applyMedia(pid, () => api.addSegment(pid, folder, voice));
        } catch (e) {
          if (e instanceof ApiError && e.code === "already_added") skipped.push(name);
          else return set({ toast: msg(e) });
        }
      }
      if (skipped.length) set({ toast: tr("seg.dupSkipped", { name: skipped.join(", ") }) });
    },

    pickVoice: async (segmentId) => {
      const pid = projectId();
      const seg = get().media?.segments.find((s) => s.segment_id === segmentId);
      if (!pid || !seg) return;
      const picker = window.electronAPI;
      if (!picker) return set({ toast: tr("common.desktopOnly") });

      let start: string | undefined = seg.voice_over?.exists ? seg.voice_over.path : undefined;
      if (!start) {
        try {
          start = (await api.suggestVoice(pid, seg.footage_folder.path)).path ?? undefined;
        } catch {
          /* ignore */
        }
      }
      const voice = await picker.selectFile({
        title: tr("seg.pickVoiceFor", { name: seg.name }),
        defaultPath: start ?? (await dialogDir("voice", pid)),
        filters: [{ name: tr("seg.audioFilter"), extensions: ["mp3", "wav"] }],
      });
      if (voice) await guarded(() => applyMedia(pid, () => api.setSegmentVoice(pid, segmentId, voice)));
    },

    removeSegment: async (segmentId) => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.removeSegment(pid, segmentId)));
    },

    addSource: async (segmentId) => {
      const pid = projectId();
      const picker = window.electronAPI;
      if (!pid) return;
      if (!picker) return set({ toast: tr("common.desktopOnly") });
      const folders = await picker.selectFolders({ title: tr("src.pickFolder"), defaultPath: await dialogDir("footage", pid), multi: true });
      if (!folders) return;
      for (const folder of folders) {
        try {
          await applyMedia(pid, () => api.addSource(pid, segmentId, folder, "own")); // Own is the default: the label is chosen by the user afterwards, never guessed
        } catch (e) {
          return set({ toast: msg(e) });
        }
      }
    },

    pickSource: async (segmentId, kind, replaceId) => {
      const pid = projectId();
      const picker = window.electronAPI;
      if (!pid) return;
      if (!picker) return set({ toast: tr("common.desktopOnly") });
      const folders = await picker.selectFolders({ title: tr(kind === "own" ? "src.pickOwn" : "src.pickStock"), defaultPath: await dialogDir("footage", pid), multi: false });
      if (!folders || folders.length === 0) return;
      try {
        await applyMedia(pid, () => api.addSource(pid, segmentId, folders[0], kind)); // add first: a part never has zero sources
        if (replaceId) await applyMedia(pid, () => api.removeSource(pid, segmentId, replaceId));
      } catch (e) {
        set({ toast: msg(e) });
      }
    },

    setSourceKind: async (segmentId, sourceId, kind) => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.setSourceKind(pid, segmentId, sourceId, kind)));
    },

    removeSource: async (segmentId, sourceId) => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.removeSource(pid, segmentId, sourceId)));
    },

    setOverride: async (segmentId, sourceId, path, kind) => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.setOverride(pid, segmentId, sourceId, path, kind)));
    },

    saveClimax: async (segmentId, description, from, to, fromText, toText) => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.setClimax(pid, segmentId, description, from, to, fromText, toText)));
    },

    confirmClimax: async (segmentId) => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.confirmClimax(pid, segmentId)));
    },

    confirmOwnOrder: async (segmentId) => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.confirmOwnOrder(pid, segmentId)));
    },

    switchToMilestone2: async () => {
      const pid = projectId();
      if (pid) await guarded(() => applyMedia(pid, () => api.setMediaMode(pid, "milestone2")));
    },

    reorderSegments: async (ids) => {
      const pid = projectId();
      const before = get().media;
      if (!pid || !before) return;
      if (ids.length === before.segments.length && ids.every((id, i) => id === before.segments[i].segment_id)) return; // dropped where it was

      // Show the new order immediately, then save. If saving fails, put the old order back.
      const byId = new Map(before.segments.map((s) => [s.segment_id, s]));
      set({ media: { ...before, segments: ids.map((id) => byId.get(id)!).filter(Boolean) } });
      try {
        await applyMedia(pid, () => api.reorderSegments(pid, ids));
      } catch (e) {
        set({ media: before, toast: msg(e) });
      }
    },

    addSharedFolders: async (kind) => {
      const picker = window.electronAPI;
      if (!picker) return set({ toast: tr("common.desktopOnly") });
      const folders = await picker.selectFolders({ title: tr(`${kind}.dialog`), defaultPath: await dialogDir(kind, projectId()), multi: true });
      if (!folders) return;
      const skipped: string[] = [];
      for (const folder of folders) {
        try {
          set({ shared: await api.addShared(kind, folder) });
        } catch (e) {
          if (e instanceof ApiError && e.code === "already_added") skipped.push(baseName(folder));
          else return set({ toast: msg(e) });
        }
      }
      if (skipped.length) set({ toast: tr("shared.dupSkipped", { name: skipped.join(", ") }) });
    },

    removeShared: async (kind, path) => {
      await guarded(async () => set({ shared: await api.removeShared(kind, path) }));
    },
  };
});
