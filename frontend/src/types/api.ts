export type ComponentState = "online" | "offline" | "not_configured" | "error";
export interface ComponentStatus { state: ComponentState; detail?: string | null; code?: string | null }

// ---- Claude link ----
export type ClaudeMode = "none" | "cli" | "api";
export interface ClaudeCandidate { path: string; version: string; source: string }
export interface ClaudeInfo {
  mode: ClaudeMode;
  cli_path: string | null;
  model: string;
  effort: string;
  candidates: ClaudeCandidate[];
  has_api_key: boolean;
  status: ComponentStatus;
}
export interface ClaudeTestResult { ok: boolean; code: string; detail: string | null; elapsed_ms: number; version: string | null }
export interface SystemStatus {
  version: string;
  backend: ComponentStatus;
  workspace: ComponentStatus;
  claude: ComponentStatus;
  premiere: ComponentStatus;
}
export interface WorkspaceInfo {
  configured: boolean;
  path: string | null;
  name: string | null;
  valid: boolean;
  error: string | null;
  onedrive_warning: boolean;
  project_count: number;
}

// ---- media ----
export interface PathStatus { path: string; exists: boolean }
export type FootageKind = "own" | "stock";
export type MediaMode = "legacy" | "milestone2";
export interface KindOverride { path: string; kind: FootageKind }
export interface SourceStatus { source_id: string; path: PathStatus; kind: FootageKind; overrides: KindOverride[] }
export interface ClimaxGuide {
  description: string;
  from_sentence: number | null;
  to_sentence: number | null;
  range_source: "user" | "claude";
  range_confirmed: boolean;
  proposal_for: string;
  proposal_note: string;
  from_text: string;
  no_climax: boolean;
  to_text: string;
}
export interface SegmentStatus {
  segment_id: string;
  name: string;
  footage_folder: PathStatus;
  voice_over: PathStatus | null;
  sources: SourceStatus[];
  climax: ClimaxGuide;
  climax_provided: boolean;
  climax_ready: boolean;
}
export interface OwnOrder {
  files: { order: number; name: string; path: string; file_key: string; source_id: string }[];
  clear: boolean;
  confirmed: boolean;
  fingerprint: string;
}
export interface ProjectMediaStatus { mode: MediaMode; segments: SegmentStatus[] }
export interface SegmentLibrary {
  sources: {
    source_id: string; path: string; kind: FootageKind; exists: boolean; video_files: number; own: number; stock: number;
    subfolders: { path: string; name: string; kind: FootageKind; inherited: boolean; video_files: number }[];
  }[];
  own_files: number;
  stock_files: number;
  duplicate_files: string[];
  name_collisions: string[];
}
export interface SentenceList {
  available: boolean;
  count: number;
  sentences: { n: number; text: string; start_seconds: number; end_seconds: number }[];
  resolved: { from_sentence: number; to_sentence: number; from_seconds: number; to_seconds: number } | null;
  error: { code: string; message: string } | null;
}
export interface SharedMediaStatus { music: PathStatus[]; sfx: PathStatus[] }
export type SharedKind = "sfx";
export type DialogKind = "footage" | "voice" | "sfx";

// ---- build (Wildlife Documentary Editor skill) ----
export interface Capability { id: string; state: "ready" | "blocked" | "optional"; detail: string | null }
export interface VoiceProbe {
  path: string | null; exists: boolean; duration_seconds: number | null; sample_rate: number | null;
  channels: number | null; codec: string | null; error: string | null;
}
export interface FootageScan { folder: string; exists: boolean; video_files: number; total_megabytes: number }
export interface PreflightPart { part_id: string; order_index: number; name: string; voice: VoiceProbe; footage: FootageScan }
export type StageState = "done" | "stale" | "failed" | "interrupted" | "running" | "pending" | "blocked";
export interface StageError { code: string; message: string; details?: Record<string, unknown> | null }
export interface PipelineStage {
  id: string; state: StageState; needs: string[]; detail: string | null;
  error?: StageError | null; attempts?: number; started_at?: string | null; finished_at?: string | null; duration_seconds?: number | null; has_output?: boolean;
}
export interface PipelineStatus { stages: PipelineStage[]; running_task: TaskInfo | null; claude_model: string; claude_effort: string; claude_efforts?: Record<string, string> }
export interface BuildPreflight {
  project_id: string;
  inputs_ok: boolean;
  parts: PreflightPart[];
  total_voice_seconds: number;
  music_folders: number;
  sfx_folders: number;
  capabilities: Capability[];
  skill: { name: string | null; version: string | null; found: boolean; path: string | null };
  stages: PipelineStage[];
}

export interface TaskInfo {
  id: string; kind: string; project_id: string;
  state: "queued" | "running" | "done" | "failed" | "cancelled";
  progress: number;
  message: string | null; message_code: string | null; message_params: Record<string, string | number> | null;
  error: { code: string; message: string } | null;
  result: { parts?: { part_id: string; state: string; error?: { code: string; message: string } }[] } | null;
  created_at: number; updated_at: number;
}
export interface PartTranscriptStatus {
  part_id: string; order_index: number; name: string; state: "missing" | "done" | "stale";
  language: string | null; duration_seconds: number | null; word_count: number; engine: string | null; model: string | null;
  alignment_quality: string | null; low_confidence_words: number; safe_gap_count: number; script_preview: string | null;
}
export interface TranscriptWord { word_id: string; segment_id: string; start_seconds: number; end_seconds: number; text: string; probability: number }
export interface TranscriptDetail {
  script: string;
  transcript: { language: string; duration_seconds: number; words: TranscriptWord[]; analysis_provenance: { engine: string; model: string; device: string } };
  alignment: { alignment_quality: string; anomalies: { type: string; word_id: string }[]; gaps: { after_word_id: string; silence_confirmed: boolean; sentence_end: boolean }[] };
}

// ---- premiere ----
export interface PremiereStatus {
  connected: boolean;
  app_version: string | null;
  project_name: string | null;
  sequence_name: string | null;
}
export interface PremiereProject {
  name: string;
  path: string;
  sequences: { name: string; id: string }[];
  activeSequence: string | null;
  rootItems: number;
}

// ---- Picture Lock ----
export type PictureLockState = "Not Locked" | "Reading" | "Locked" | "Timeline Changed" | "Lock Failed";
export interface PictureLockError { code: string; message: string; details?: Record<string, any> }
export interface PictureLockInfo {
  version: number; locked_at: string; project_path: string; project_name: string | null; sequence_name: string; sequence_id: string; fingerprint: string; previous_version: number | null;
  fps: { num: number; den: number; text: string } | null;
  counts: { video_clips: number; footage_clips: number; adjustment_layers: number; disabled_clips: number; footage_files: number; files_needing_analysis: number; files_unverified: number };
  audio_tracks: number; app_managed_audio_tracks: number[]; covers: string[]; does_not_cover: string[];
}
export interface PictureLockCheck { result: "VALID" | "CHANGED" | "UNVERIFIABLE"; reasons: { code: string; message: string }[]; at: string; lock_version?: number; difference?: Record<string, any> }
export interface PictureLockStatus {
  state: PictureLockState; reading: { operation: string; since: string } | null; error: PictureLockError | null; failed_operation?: string; failed_at?: string;
  lock?: PictureLockInfo; versions?: number[]; last_check?: PictureLockCheck; verification?: { verified: boolean; last_result: string; unverifiable_reasons: { code: string; message: string }[] | null }; limits: string[];
}
export interface PictureLockResult { ok: boolean; operation: string; error?: PictureLockError; lock_version?: number; unchanged_from_previous?: boolean; verify?: PictureLockCheck; status: PictureLockStatus }

// ---- projects ----
export interface ProjectSummary {
  project_id: string;
  name: string;
  created_at: string;
  updated_at: string;
  status: string;
  error?: string | null;
}
export interface ProjectModel extends ProjectSummary { schema_version: number; media_manifest: string }
export interface ProjectMedia {
  schema_version: number;
  segments: { segment_id: string; footage_folder: string; voice_over: string | null }[];
}
export interface ProjectDetail { project: ProjectModel; media: ProjectMedia }

export interface PickerOptions { title?: string; defaultPath?: string; filters?: { name: string; extensions: string[] }[] }

declare global {
  interface Window {
    electronAPI?: {
      getBackendInfo(): Promise<{ baseUrl: string | null; token: string | null; error: string | null }>;
      selectFolders(opts?: { title?: string; defaultPath?: string; multi?: boolean }): Promise<string[] | null>;
      selectFile(opts?: PickerOptions): Promise<string | null>;
    };
  }
}

export interface SfxPlanInfo {
  version: number; created_at: string; lock_version: number; current: boolean;
  stats: { clips: number; clips_analysed: number; scenes: number; water_scenes: number; cues: Record<string, number>; seconds: Record<string, number>; analysis_failed?: number };
  notes: string[]; gaps: { layer: string; need: string[]; why: string }[]; skipped_count: number; skipped_sample: { role: string; start: number; end: number; why: string }[]; limits: string[];
}
export interface SfxVoice { enabled: boolean; gain_db?: number; clips?: number; of?: number; note?: string; error?: string; failed?: { reason: string }[] }
export interface SfxApplied { voice?: SfxVoice; applied_at: string; plan_version: number; clips_in_premiere: number; clips_expected: number; picture_still_valid: boolean; saved: boolean; created_tracks: number }
export interface SfxStatus {
  ready: boolean; problems: { code: string; message: string }[]; settings: { library_path: string | null; analysis_python: string | null; yolo_weights: string | null }; roles: string[]; prefix: string;
  locked: boolean; lock?: { version: number; fingerprint: string; footage_clips: number; analysed_clips: number; estimated_analysis_minutes: number };
  plan?: SfxPlanInfo; applied?: SfxApplied; job?: TaskInfo;
  narration?: SfxNarration;
}

export interface SfxNarration {
  parts: Record<string, { state: "present" | "missing" | "stale"; why?: string; events?: number }>; present: number; total: number; complete: boolean;
  last_plan?: { used: boolean; covered_seconds: number; parts: Record<string, { tags: string; voice: string; why: string; covered_seconds?: number }>; effects: { kept: number; added: number; removed: number }; candidates: number; dropped: number };
}

export interface SfxSettingsInfo { library_path: string | null; analysis_python: string | null; yolo_weights: string | null; problems: { code: string; message: string }[]; voice_gain_db: number | null }
