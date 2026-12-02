import type { OwnOrder, FootageKind, MediaMode, SegmentLibrary, SentenceList, BuildPreflight, PipelineStatus, PartTranscriptStatus, TaskInfo, TranscriptDetail, ClaudeInfo, ClaudeMode, ClaudeTestResult, DialogKind, PictureLockResult, PictureLockStatus, SfxSettingsInfo, SfxStatus, PremiereProject, PremiereStatus, ProjectDetail, ProjectMediaStatus, ProjectSummary, SharedKind, SharedMediaStatus, SystemStatus, WorkspaceInfo } from "../types/api";

let baseUrl = "http://127.0.0.1:8765"; // fallback for running the UI in a plain browser
let token = "";

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number, public details?: Record<string, unknown> | null) {
    super(message);
  }
}

/** Returns an error message if Electron could not start the backend. */
export async function initApi(): Promise<string | null> {
  const info = await window.electronAPI?.getBackendInfo();
  if (info) {
    if (!info.baseUrl) return info.error ?? "Backend is not running.";
    baseUrl = info.baseUrl;
    token = info.token ?? "";
  }
  return null;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(baseUrl + "/api/v1" + path, {
      ...init,
      headers: { "Content-Type": "application/json", "x-wae-token": token, ...(init.headers ?? {}) },
    });
  } catch {
    throw new ApiError("backend_unreachable", "Cannot reach the Python backend.", 0);
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(body?.error?.code ?? "error", body?.error?.message ?? res.statusText, res.status, body?.error?.details);
  }
  return body as T;
}

export const api = {
  status: () => request<SystemStatus>("/system/status"),
  claude: () => request<ClaudeInfo>("/claude"),
  claudeUpdate: (mode: ClaudeMode, cli_path: string | null, model?: string, effort?: string) =>
    request<ClaudeInfo>("/claude", { method: "PUT", body: JSON.stringify({ mode, cli_path, model, effort }) }),
  claudeDetect: () => request<ClaudeInfo>("/claude/detect", { method: "POST" }),
  claudeSaveKey: (key: string) => request<ClaudeInfo>("/claude/api-key", { method: "PUT", body: JSON.stringify({ key }) }),
  claudeDeleteKey: () => request<ClaudeInfo>("/claude/api-key", { method: "DELETE" }),
  claudeTest: () => request<ClaudeTestResult>("/claude/test", { method: "POST" }),
  premiereStatus: () => request<PremiereStatus>("/premiere/status"),
  premiereProject: () => request<PremiereProject>("/premiere/project"),
  workspace: () => request<WorkspaceInfo>("/workspace"),
  selectWorkspace: (path: string) => request<WorkspaceInfo>("/workspace/select", { method: "POST", body: JSON.stringify({ path }) }),
  projects: () => request<ProjectSummary[]>("/projects"),
  createProject: (name: string) => request<ProjectDetail>("/projects", { method: "POST", body: JSON.stringify({ name }) }),
  getProject: (id: string) => request<ProjectDetail>(`/projects/${id}`),
  renameProject: (id: string, name: string) => request<ProjectDetail>(`/projects/${id}`, { method: "PATCH", body: JSON.stringify({ name }) }),
  media: (id: string) => request<ProjectMediaStatus>(`/projects/${id}/media`),
  addSegment: (id: string, footage_folder: string, voice_over?: string | null, kind: FootageKind = "own") =>
    request<ProjectMediaStatus>(`/projects/${id}/segments`, { method: "POST", body: JSON.stringify({ footage_folder, voice_over: voice_over ?? null, kind }) }),
  setSegmentVoice: (id: string, seg: string, path: string) =>
    request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/voice`, { method: "POST", body: JSON.stringify({ path }) }),
  removeSegment: (id: string, seg: string) => request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}`, { method: "DELETE" }),
  reorderSegments: (id: string, ids: string[]) =>
    request<ProjectMediaStatus>(`/projects/${id}/segments/reorder`, { method: "POST", body: JSON.stringify({ ids }) }),
  addSource: (id: string, seg: string, path: string, kind: FootageKind) =>
    request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/sources`, { method: "POST", body: JSON.stringify({ path, kind }) }),
  setSourceKind: (id: string, seg: string, source: string, kind: FootageKind) =>
    request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/sources/${source}`, { method: "PUT", body: JSON.stringify({ kind }) }),
  removeSource: (id: string, seg: string, source: string) => request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/sources/${source}`, { method: "DELETE" }),
  setOverride: (id: string, seg: string, source: string, path: string, kind: FootageKind | null) =>
    request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/sources/${source}/override`, { method: "PUT", body: JSON.stringify({ path, kind }) }),
  segmentLibrary: (id: string, seg: string) => request<SegmentLibrary>(`/projects/${id}/segments/${seg}/library`),
  segmentSentences: (id: string, seg: string) => request<SentenceList>(`/projects/${id}/segments/${seg}/sentences`),
  setClimax: (id: string, seg: string, description: string, from_sentence: number | null, to_sentence: number | null, from_text: string, to_text: string, no_climax = false) =>
    request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/climax`, { method: "PUT", body: JSON.stringify({ description, from_sentence, to_sentence, from_text, to_text, no_climax }) }),
  confirmClimax: (id: string, seg: string) => request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/climax/confirm`, { method: "POST" }),
  ownOrder: (id: string, seg: string) => request<OwnOrder>(`/projects/${id}/segments/${seg}/own-order`),
  confirmOwnOrder: (id: string, seg: string) => request<ProjectMediaStatus>(`/projects/${id}/segments/${seg}/own-order/confirm`, { method: "POST" }),
  setMediaMode: (id: string, mode: MediaMode) => request<ProjectMediaStatus>(`/projects/${id}/media/mode`, { method: "PUT", body: JSON.stringify({ mode }) }),
  suggestVoice: (id: string, folder: string) =>
    request<{ path: string | null }>(`/projects/${id}/suggest-voice?folder=${encodeURIComponent(folder)}`),
  shared: () => request<SharedMediaStatus>("/shared-media"),
  addShared: (kind: SharedKind, path: string) =>
    request<SharedMediaStatus>("/shared-media/folders", { method: "POST", body: JSON.stringify({ kind, path }) }),
  removeShared: (kind: SharedKind, path: string) =>
    request<SharedMediaStatus>(`/shared-media/folders?kind=${kind}&path=${encodeURIComponent(path)}`, { method: "DELETE" }),
  dialogDir: (kind: DialogKind, projectId?: string) =>
    request<{ path: string | null }>(`/dialog-dir?kind=${kind}${projectId ? `&project_id=${projectId}` : ""}`),
  saveProject: (id: string) => request<{ saved: boolean; parts: number; saved_at: string }>(`/projects/${id}/save`, { method: "POST" }),
  buildPreflight: (id: string) => request<BuildPreflight>(`/projects/${id}/build/preflight`),
  pipeline: (id: string) => request<PipelineStatus>(`/projects/${id}/build/pipeline`),
  runPipeline: (id: string, forceStage?: string) =>
    request<TaskInfo>(`/projects/${id}/build/run`, { method: "POST", body: JSON.stringify({ force_stage: forceStage ?? null }) }),
  stageOutput: (id: string, stage: string) => request<Record<string, any>>(`/projects/${id}/build/stages/${stage}/output`),
  transcripts: (id: string) => request<PartTranscriptStatus[]>(`/projects/${id}/build/transcripts`),
  transcribe: (id: string, force = false) => request<TaskInfo>(`/projects/${id}/build/transcribe`, { method: "POST", body: JSON.stringify({ force }) }),
  partTranscript: (id: string, partId: string) => request<TranscriptDetail>(`/projects/${id}/build/parts/${partId}/transcript`),
  task: (taskId: string) => request<TaskInfo>(`/tasks/${taskId}`),
  cancelTask: (taskId: string) => request<TaskInfo>(`/tasks/${taskId}/cancel`, { method: "POST" }),
  pictureLock: (id: string) => request<PictureLockStatus>(`/projects/${id}/picture-lock`),
  pictureLockLock: (id: string) => request<PictureLockResult>(`/projects/${id}/picture-lock/lock`, { method: "POST" }),
  pictureLockCheck: (id: string) => request<PictureLockResult>(`/projects/${id}/picture-lock/check`, { method: "POST" }),
  sfxSettings: () => request<SfxSettingsInfo>("/sfx/settings"),
  sfxSettingsUpdate: (library_path: string) => request<SfxSettingsInfo>("/sfx/settings", { method: "PUT", body: JSON.stringify({ library_path }) }),
  sfx: (id: string) => request<SfxStatus>(`/projects/${id}/sfx`),
  sfxAnalyse: (id: string) => request<TaskInfo>(`/projects/${id}/sfx/analyse`, { method: "POST" }),
  sfxTagNarration: (id: string, force = false) => request<TaskInfo>(`/projects/${id}/sfx/narration-tags${force ? "?force=true" : ""}`, { method: "POST" }),
  sfxApply: (id: string) => request<{ ok: boolean; applied: Record<string, unknown> }>(`/projects/${id}/sfx/apply`, { method: "POST" }),
  sfxRemove: (id: string) => request<{ ok: boolean; removed: number }>(`/projects/${id}/sfx/remove`, { method: "POST" }),
  pictureLockRelock: (id: string, allow_target_change = false) =>
    request<PictureLockResult>(`/projects/${id}/picture-lock/relock`, { method: "POST", body: JSON.stringify({ allow_target_change }) }),
  deleteProject: (id: string) => request<void>(`/projects/${id}`, { method: "DELETE" }),
};
