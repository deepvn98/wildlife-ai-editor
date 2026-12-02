from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Optional[dict] = None


class ErrorResponse(BaseModel):
    error: ErrorBody


# ---- workspace ----
class WorkspaceFile(BaseModel):
    schema_version: int = 1
    workspace_id: str
    name: str
    created_at: str


class WorkspaceInfo(BaseModel):
    configured: bool
    path: Optional[str] = None
    name: Optional[str] = None
    valid: bool = False
    error: Optional[str] = None
    onedrive_warning: bool = False
    project_count: int = 0


class WorkspaceSelect(BaseModel):
    path: str = Field(min_length=1)


# ---- project media (media.json, schema v2) ----
FootageKind = Literal["own", "stock"]
MediaMode = Literal["legacy", "milestone2"]


class KindOverride(BaseModel):
    """A sub-folder (or file) of a footage source that carries its own label instead of inheriting its parent's."""

    path: str
    kind: FootageKind


class FootageSource(BaseModel):
    """A footage folder of a part, labelled by the user. `own` = footage the user already cut and chose; `stock` = supporting footage."""

    source_id: str
    path: str
    kind: FootageKind = "own"  # the default: nothing is guessed from the pictures
    overrides: list[KindOverride] = []


class ClimaxGuide(BaseModel):
    """What the user says about the climax of a part: a description of the action, and/or the range of voice sentences it covers (1-based, inclusive).
    When both are given the user's range is the official one; the description only guides and may be questioned, never changes the range."""

    description: str = ""
    from_sentence: Optional[int] = None
    to_sentence: Optional[int] = None
    range_source: Literal["user", "claude"] = "user"  # "claude": the range was proposed from the description and waits for the user's confirmation
    range_confirmed: bool = False
    proposal_for: str = ""  # fingerprint of the description a Claude proposal was made for: a confirmed proposal stays valid while the description does not change
    proposal_note: str = ""  # why Claude chose that range
    from_text: str = ""  # the first and the last sentence of the climax, copied by the user from the voice script. Matched exactly against the transcript once the voice is
    to_text: str = ""  # transcribed; together they ARE the range (the user's own, nothing to confirm, Claude is not asked)
    no_climax: bool = False  # the user says this part has no climax (a rest section): it needs no guide and is built without a climax range


class Segment(BaseModel):
    """One part of the video: footage folders and the voice-over that narrates it. `footage_folder` stays as the first folder (older code and files read it)."""

    segment_id: str
    footage_folder: str
    voice_over: Optional[str] = None
    sources: list[FootageSource] = []
    climax: ClimaxGuide = ClimaxGuide()
    own_order_confirmed_for: str = ""  # fingerprint of the Own order the user confirmed (only needed when the file names do not make the order clear)

    @model_validator(mode="after")
    def _sources_from_the_folder(self):
        if not self.sources:  # a part saved by an older version: its one folder is an Own source
            self.sources = [FootageSource(source_id="src_main", path=self.footage_folder)]
        return self


class ProjectMedia(BaseModel):
    schema_version: int = 3
    # A project made before milestone 2 keeps the old behaviour until the user switches it; it never goes back silently. New projects start in milestone2.
    mode: MediaMode = "milestone2"
    segments: list[Segment] = []  # list order = order the parts are joined in the final video


# ---- project ----
class ProjectModel(BaseModel):
    schema_version: int = 1
    project_id: str
    name: str
    created_at: str
    updated_at: str
    status: Literal["active", "archived"] = "active"
    media_manifest: str = "media.json"


class ProjectSummary(BaseModel):
    project_id: str
    name: str
    created_at: str
    updated_at: str
    status: str
    error: Optional[str] = None


class ProjectDetail(BaseModel):
    project: ProjectModel
    media: ProjectMedia


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ProjectPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    status: Optional[Literal["active", "archived"]] = None


# ---- media API views (include on-disk existence) ----
SharedKind = Literal["music", "sfx"]
DialogKind = Literal["footage", "voice", "music", "sfx"]


class PathStatus(BaseModel):
    path: str
    exists: bool


class SourceStatus(BaseModel):
    source_id: str
    path: PathStatus
    kind: FootageKind
    overrides: list[KindOverride] = []


class SegmentStatus(BaseModel):
    segment_id: str
    name: str
    footage_folder: PathStatus
    voice_over: Optional[PathStatus] = None
    sources: list[SourceStatus] = []
    climax: ClimaxGuide = ClimaxGuide()
    climax_provided: bool = False  # a description or a sentence range exists
    climax_ready: bool = False  # a range exists and is the user's own or a confirmed proposal: the picture plan may use it


class ProjectMediaStatus(BaseModel):
    mode: MediaMode = "milestone2"
    segments: list[SegmentStatus] = []


class SharedMediaStatus(BaseModel):
    music: list[PathStatus] = []
    sfx: list[PathStatus] = []


class SegmentAdd(BaseModel):
    footage_folder: str = Field(min_length=1)
    voice_over: Optional[str] = None
    kind: FootageKind = "own"  # the label of this first footage folder: Own (already cut) or Stock (supporting library)


class SegmentVoice(BaseModel):
    path: str = Field(min_length=1)


class SegmentReorder(BaseModel):
    ids: list[str]


class SourceAdd(BaseModel):
    path: str = Field(min_length=1)
    kind: FootageKind = "own"


class SourceKindSet(BaseModel):
    kind: FootageKind


class SourceOverrideSet(BaseModel):
    path: str = Field(min_length=1)
    kind: Optional[FootageKind] = None  # None removes the override: the folder inherits its parent's label again


class ClimaxSet(BaseModel):
    description: str = Field(default="", max_length=4000)
    from_text: str = Field(default="", max_length=2000)
    to_text: str = Field(default="", max_length=2000)
    from_sentence: Optional[int] = Field(default=None, ge=1)
    to_sentence: Optional[int] = Field(default=None, ge=1)
    no_climax: bool = False


class MediaModeSet(BaseModel):
    mode: MediaMode


class SharedFolderAdd(BaseModel):
    kind: SharedKind
    path: str = Field(min_length=1)


class PathSuggestion(BaseModel):
    path: Optional[str] = None


# ---- build (Wildlife Documentary Editor skill) ----
CapabilityState = Literal["ready", "blocked", "optional"]
StageState = Literal["done", "stale", "failed", "interrupted", "running", "pending", "blocked"]


class TaskError(BaseModel):
    code: str
    message: str


class TaskInfo(BaseModel):
    id: str
    kind: str
    project_id: str
    state: Literal["queued", "running", "done", "failed", "cancelled"]
    progress: float = 0.0
    message: Optional[str] = None  # English, for logs
    message_code: Optional[str] = None  # lets the UI show the message in the user's language
    message_params: Optional[dict] = None
    error: Optional[TaskError] = None
    result: Optional[dict] = None
    created_at: float
    updated_at: float


class RunRequest(BaseModel):
    force_stage: Optional[str] = None  # redo this finished stage, then continue with whatever it made stale


class TranscribeRequest(BaseModel):
    force: bool = False  # redo even if an up-to-date transcript exists


class PartTranscriptStatus(BaseModel):
    part_id: str
    order_index: int
    name: str
    state: Literal["missing", "done", "stale"]  # stale = the voice file changed after it was transcribed
    language: Optional[str] = None
    duration_seconds: Optional[float] = None
    word_count: int = 0
    engine: Optional[str] = None
    model: Optional[str] = None
    alignment_quality: Optional[str] = None  # good | needs_review
    low_confidence_words: int = 0
    safe_gap_count: int = 0
    script_preview: Optional[str] = None


class Capability(BaseModel):
    id: str
    state: CapabilityState
    detail: Optional[str] = None


class VoiceProbe(BaseModel):
    path: Optional[str] = None
    exists: bool = False
    duration_seconds: Optional[float] = None
    sample_rate: Optional[int] = None
    channels: Optional[int] = None
    codec: Optional[str] = None
    error: Optional[str] = None


class FootageScan(BaseModel):
    folder: str
    exists: bool
    video_files: int = 0
    total_megabytes: float = 0.0


class PreflightPart(BaseModel):
    part_id: str
    order_index: int
    name: str
    voice: VoiceProbe
    footage: FootageScan


class SkillInfo(BaseModel):
    name: Optional[str] = None
    version: Optional[str] = None
    found: bool
    path: Optional[str] = None


class StageError(BaseModel):
    code: str
    message: str
    details: Optional[dict] = None


class PipelineStage(BaseModel):
    id: str
    state: StageState
    needs: list[str] = []  # capability ids this stage depends on
    detail: Optional[str] = None
    error: Optional[StageError] = None
    attempts: int = 0
    started_at: Optional[str] = None  # when the LAST attempt started (UTC)
    finished_at: Optional[str] = None
    duration_seconds: Optional[float] = None  # the last attempt, started to finished; None while it runs or when unknown
    has_output: bool = False


class PipelineStatus(BaseModel):
    stages: list[PipelineStage]
    running_task: Optional[TaskInfo] = None
    claude_model: str = "claude-sonnet-5-5"  # what the Claude steps will use (from Settings)
    claude_effort: str = "medium"
    claude_efforts: dict[str, str] = {}  # per Claude step: some steps never run below High


class BuildPreflight(BaseModel):
    project_id: str
    inputs_ok: bool  # every part has a readable voice and an existing footage folder
    parts: list[PreflightPart]
    total_voice_seconds: float
    music_folders: int
    sfx_folders: int
    capabilities: list[Capability]
    skill: SkillInfo
    stages: list[PipelineStage]


# ---- premiere ----
class PremiereStatus(BaseModel):
    connected: bool
    app_version: Optional[str] = None
    project_name: Optional[str] = None
    sequence_name: Optional[str] = None


# ---- system ----
class ComponentStatus(BaseModel):
    state: Literal["online", "offline", "not_configured", "error"]
    detail: Optional[str] = None
    code: Optional[str] = None  # machine-readable reason, so the UI can show it in the user's language


# ---- Claude link ----
ClaudeMode = Literal["none", "cli", "api"]


class ClaudeCandidate(BaseModel):
    path: str
    version: str
    source: str


class ClaudeInfo(BaseModel):
    mode: ClaudeMode
    cli_path: Optional[str] = None  # None = automatic
    model: str = "claude-sonnet-5-5"
    effort: str = "medium"
    candidates: list[ClaudeCandidate] = []
    has_api_key: bool = False
    status: ComponentStatus


class ClaudeUpdate(BaseModel):
    mode: ClaudeMode
    cli_path: Optional[str] = None
    model: Optional[str] = Field(default=None, min_length=1, max_length=80)
    effort: Optional[Literal["low", "medium", "high", "xhigh", "max"]] = None


class ApiKeyBody(BaseModel):
    key: str = Field(min_length=1)


class ClaudeTestResult(BaseModel):
    ok: bool
    code: str
    detail: Optional[str] = None
    elapsed_ms: int = 0
    version: Optional[str] = None


class SystemStatus(BaseModel):
    version: str
    backend: ComponentStatus
    workspace: ComponentStatus
    claude: ComponentStatus
    premiere: ComponentStatus
