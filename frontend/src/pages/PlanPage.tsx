import { useEffect, useState } from "react";
import { CircleAlert, CircleCheck, CircleDashed, CircleMinus, CirclePlay, Clapperboard, Loader2, RefreshCw, RotateCcw, X } from "lucide-react";
import { api } from "../services/api";
import { useApp } from "../stores/appStore";
import { EmptyState, PageHeader, basename } from "../components/ui";
import StageOutput, { mmss } from "../components/StageViews";
import { Elapsed, fmtDuration } from "../components/Elapsed";
import PictureLockCard from "../components/PictureLockCard";
import AutoSfxCard from "../components/AutoSfxCard";
import { useT, type TKey } from "../i18n";
import type { BuildPreflight, Capability, PartTranscriptStatus, PipelineStage, PreflightPart, StageState, TaskInfo, TranscriptDetail } from "../types/api";

type T = ReturnType<typeof useT>;

const CAP_STYLE: Record<Capability["state"], { dot: string; text: string }> = {
  ready: { dot: "bg-ok", text: "text-ok" },
  blocked: { dot: "bg-err", text: "text-err" },
  optional: { dot: "bg-warn", text: "text-warn" },
};

const STATE_STYLE: Record<StageState, { color: string }> = {
  done: { color: "text-ok" }, stale: { color: "text-warn" }, failed: { color: "text-err" }, interrupted: { color: "text-warn" },
  running: { color: "text-accent" }, pending: { color: "text-mute" }, blocked: { color: "text-err" },
};

/** "Edit Plan": runs the Wildlife Documentary Editor skill from the saved project to a timeline in Premiere. */
export default function PlanPage() {
  const { current, preflight, preflightLoading, preflightError, runPreflight, loadPipeline } = useApp();
  const t = useT();

  useEffect(() => {
    if (current && !preflight && !preflightLoading && !preflightError) void runPreflight();
  }, [current, preflight, preflightLoading, preflightError, runPreflight]);
  useEffect(() => { if (current) void loadPipeline(); }, [current, loadPipeline]);

  if (!current) {
    return (
      <>
        <PageHeader title={t("plan.title")} />
        <EmptyState icon={<Clapperboard size={28} />} title={t("common.noProject")} text={t("plan.noProject")} />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={t("plan.title")}
        subtitle={t("plan.sub")}
        actions={
          <button className="btn whitespace-nowrap" disabled={preflightLoading} onClick={() => { void runPreflight(); void loadPipeline(); }}>
            {preflightLoading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} {t("plan.rerun")}
          </button>
        }
      />
      {preflightLoading && !preflight && <div className="flex items-center gap-2 text-mute"><Loader2 size={14} className="animate-spin" /> {t("plan.checking")}</div>}
      {preflightError && <div role="alert" className="flex items-center gap-2 text-err"><CircleAlert size={15} /> {preflightError}</div>}
      {preflight && <Report report={preflight} t={t} />}
    </>
  );
}

function Report({ report, t }: { report: BuildPreflight; t: T }) {
  const transcripts = useApp((s) => s.transcripts);
  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <SkillLine report={report} t={t} />
      <RunPanel t={t} />
      <PictureLockCard />
      <AutoSfxCard />
      <Stages report={report} t={t} />
      <Inputs report={report} t={t} />
      <Tools caps={report.capabilities} t={t} />
      {transcripts.some((p) => p.state !== "missing") && <Transcripts parts={transcripts} t={t} />}
    </div>
  );
}

function SkillLine({ report, t }: { report: BuildPreflight; t: T }) {
  const s = report.skill;
  return (
    <div className="flex items-center gap-2 text-mute">
      <span className="font-semibold text-fg">{t("plan.skill")}:</span>
      {s.found ? <span>{s.name} v{s.version}</span> : <span className="text-err">{t("plan.skillMissing")}</span>}
    </div>
  );
}

// ------------------------------------------------------------------ run panel: progress, cancel, outcome
function taskText(task: TaskInfo, t: T): string {
  if (!task.message_code) return "";
  const p = { ...(task.message_params ?? {}) } as Record<string, string | number>;
  if (typeof p.stage === "string") p.name = t(`plan.stage.${p.stage}` as TKey);
  if (typeof p.what === "string") p.what = t(`plan.what.${p.what}` as TKey);
  const key = `plan.task.${task.message_code}` as TKey;
  const text = t(key, p);
  return text === key ? task.message ?? "" : text;
}

function RunPanel({ t }: { t: T }) {
  const { task, pipeline, cancelTask, startBuild } = useApp();
  const active = !!task && (task.state === "queued" || task.state === "running");
  const failedStage = pipeline?.stages.find((s) => s.state === "failed" || s.state === "interrupted");
  return (
    <section className="card p-3">
      {active ? (
        <div className="flex flex-col gap-2">
          <div className="flex items-center gap-3">
            <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-card2" role="progressbar" aria-valuenow={Math.round(task.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
              <div className="h-full rounded-full bg-accent transition-all" style={{ width: `${Math.max(2, Math.round(task.progress * 100))}%` }} />
            </div>
            <span className="w-[44px] shrink-0 text-right tabular-nums">{Math.round(task.progress * 100)}%</span>
            <button className="btn" onClick={() => void cancelTask()}><X size={14} /> {t("plan.btn.cancel")}</button>
          </div>
          <div className="flex items-center gap-2 text-mute"><Loader2 size={13} className="animate-spin" /> {t("plan.run.running")} {taskText(task, t)}</div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <button className="btn btn-primary" onClick={() => void startBuild()}><Clapperboard size={15} /> {t("plan.btn.build")}</button>
          {task?.state === "done" && <span className="flex items-center gap-2 text-ok"><CircleCheck size={15} /> {t("plan.run.done")}</span>}
          {task?.state === "failed" && failedStage && <span role="alert" className="flex items-center gap-2 text-err"><CircleAlert size={15} /> {t("plan.run.stopped", { stage: t(`plan.stage.${failedStage.id}` as TKey) })}</span>}
          {task?.state === "cancelled" && <span className="text-warn">{t("plan.run.cancelled")}</span>}
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ stages
function failedChecks(d: Record<string, unknown> | null | undefined): string {
  const list = (d?.failed as { detail: string }[] | undefined) ?? [];
  return list.map((c) => c.detail).join("; ");
}

function errorText(e: { code: string; message: string; details?: Record<string, unknown> | null }, t: T, language: string): string {
  const key = `plan.err.${e.code}` as TKey;
  const d = e.details ?? {};
  let when = "";
  if (typeof d.resets_at_epoch === "number") when = ` (${language === "vi" ? "đặt lại lúc" : "resets at"} ${new Date(d.resets_at_epoch * 1000).toLocaleTimeString(language === "vi" ? "vi-VN" : "en-US", { hour: "2-digit", minute: "2-digit" })})`;
  const text = t(key, { msg: e.message, reason: String(d.reason ?? e.message), list: failedChecks(d) || e.message, name: String(d.open_project ?? "?"), parts: Array.isArray(d.parts) ? d.parts.join(", ") : "", when });
  return text === key ? t("plan.err.generic", { msg: e.message }) : text;
}

// Steps that are done by Claude (the others use local tools: ffmpeg, faster-whisper, Premiere).
const CLAUDE_STAGES = new Set(["story_map", "pacing_pass_a", "footage_index", "pacing_pass_b", "action_sequence", "visual_plan", "sequence_review"]);
const EFFORT_LABEL: Record<string, string> = { low: "Low", medium: "Medium", high: "High", xhigh: "XHigh", max: "Max" };

const effortLabel = (e: string) => EFFORT_LABEL[e] ?? e;

/** "claude-sonnet-5-5" -> "Claude Sonnet 5.5". Unknown ids are shown as they are. */
export function modelLabel(id: string): string {
  const m = /^claude-([a-z]+)-(\d+)-(\d+)$/.exec(id);
  return m ? `Claude ${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}.${m[3]}` : id;
}

function Stages({ report, t }: { report: BuildPreflight; t: T }) {
  const { pipeline, task, runPipeline, language } = useApp();
  const [open, setOpen] = useState<string | null>(null);
  const active = !!task && (task.state === "queued" || task.state === "running");
  const stages: PipelineStage[] = pipeline?.stages ?? report.stages.filter((s) => s.id !== "preflight");
  const execDone = stages.find((s) => s.id === "execute")?.state === "done";
  const totalSeconds = stages.reduce((n, s) => n + (s.duration_seconds ?? 0), 0);
  const rows: PipelineStage[] = [{ id: "preflight", state: "done", needs: [], detail: null }, ...stages];

  function redo(s: PipelineStage) {
    if (!confirm(s.id === "execute" ? t("plan.redoExecWarn") : execDone ? t("plan.redoWarn") : t("plan.redoWarn"))) return;
    void runPipeline(s.id);
  }

  return (
    <section className="card p-3">
      <h2 className="m-0 text-[14px] font-semibold">{t("plan.stages")}</h2>
      <p className="m-0 mb-2 text-mute">{t("plan.stagesNote2")}{totalSeconds > 0 && <span> · {t("plan.timeTotal")} {fmtDuration(totalSeconds)}</span>}</p>
      <ol className="m-0 flex list-none flex-col gap-2 p-0">
        {rows.map((s, i) => {
          const Icon = s.state === "done" ? CircleCheck : s.state === "failed" || s.state === "blocked" ? CircleMinus : s.state === "running" ? Loader2 : s.state === "interrupted" || s.state === "stale" ? CircleAlert : CircleDashed;
          const color = STATE_STYLE[s.state].color;
          const canRetry = (s.state === "failed" || s.state === "interrupted") && !active;
          const canRedo = (s.state === "done" || s.state === "stale") && s.id !== "preflight" && !active;
          return (
            <li key={s.id} className="flex items-start gap-3">
              <span className="w-[18px] shrink-0 text-right text-mute">{i + 1}</span>
              <Icon size={15} className={`mt-0.5 shrink-0 ${color} ${s.state === "running" ? "animate-spin" : ""}`} />
              <span className="min-w-0 flex-1">
                <span className="font-semibold">{t(`plan.stage.${s.id}` as TKey)}</span>
                {CLAUDE_STAGES.has(s.id) && pipeline && <span className="text-mute"> ({modelLabel(pipeline.claude_model)} {effortLabel(pipeline.claude_efforts?.[s.id] ?? pipeline.claude_effort)})</span>}
                {s.error && <span role="alert" className="block text-err">{errorText(s.error, t, language)}</span>}
                {s.state === "blocked" && <span className="block text-err">{s.detail}</span>}
                {(s.attempts ?? 0) > 1 && <span className="block text-mute">{t("plan.attempts", { n: s.attempts ?? 0 })}</span>}
                {s.state === "running" && s.started_at && <span className="block text-mute">{t("plan.timeRunning")} <Elapsed since={s.started_at} /></span>}
                {s.state !== "running" && s.duration_seconds != null && <span className="block text-mute">{t("plan.time")} {fmtDuration(s.duration_seconds)}</span>}
                <span className="mt-1 flex flex-wrap gap-2">
                  {canRetry && <button className="btn btn-primary" onClick={() => void runPipeline()}><RotateCcw size={13} /> {t("plan.btn.retry")}</button>}
                  {canRedo && <button className="btn" onClick={() => redo(s)}><CirclePlay size={13} /> {t("plan.btn.redo")}</button>}
                  {s.has_output && s.id !== "transcribe" && <button className="btn" onClick={() => setOpen(open === s.id ? null : s.id)}>{open === s.id ? t("plan.btn.hide") : t("plan.btn.show")}</button>}
                </span>
                {open === s.id && <StageOutput stage={s.id} version={s.finished_at} />}
              </span>
              <span className={`shrink-0 ${color}`}>{t(`plan.stageState.${s.state}` as TKey)}</span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

// ------------------------------------------------------------------ inputs, tools
function Inputs({ report, t }: { report: BuildPreflight; t: T }) {
  return (
    <section className="card p-3">
      <h2 className="m-0 mb-2 text-[14px] font-semibold">{t("plan.inputs")}</h2>
      <div className={`mb-2 flex items-start gap-2 ${report.inputs_ok ? "text-ok" : "text-warn"}`}>
        {report.inputs_ok ? <CircleCheck size={15} className="mt-0.5 shrink-0" /> : <CircleAlert size={15} className="mt-0.5 shrink-0" />}
        <span>{report.inputs_ok ? t("plan.inputsOk") : t("plan.inputsBad")}</span>
      </div>
      <div className="flex flex-col gap-2">
        {report.parts.map((p) => <PartRow key={p.part_id} part={p} t={t} />)}
      </div>
      <p className="mb-0 mt-2 text-mute">
        {t("plan.totals", { voice: mmss(report.total_voice_seconds), sfx: report.sfx_folders })}
      </p>
    </section>
  );
}

function PartRow({ part: p, t }: { part: PreflightPart; t: T }) {
  const v = p.voice;
  const voiceBad = !!v.error || !v.exists;
  const footageBad = !p.footage.exists || p.footage.video_files === 0;
  const voiceErr = v.error ? (`plan.voiceErr.${v.error}` as TKey) : null;
  return (
    <div className="rounded-lg bg-bg p-2">
      <div className="font-semibold">{t("seg.part", { n: p.order_index + 1 })} · {p.name}</div>
      <div className={`flex flex-wrap items-center gap-x-3 ${voiceBad ? "text-err" : "text-mute"}`}>
        <span>{t("plan.voice")}:</span>
        {v.path ? <span className="break-all">{basename(v.path)}</span> : null}
        {voiceErr ? <span>{t(voiceErr) === voiceErr ? v.error : t(voiceErr)}</span> : (
          <span>{mmss(v.duration_seconds ?? 0)} · {v.codec} · {v.sample_rate} Hz · {v.channels} ch</span>
        )}
      </div>
      <div className={`flex flex-wrap items-center gap-x-3 ${footageBad ? "text-err" : "text-mute"}`}>
        <span>{t("plan.footage")}:</span>
        <span className="break-all">{p.footage.folder}</span>
        <span>
          {!p.footage.exists ? t("plan.footageMissing") : p.footage.video_files === 0 ? t("plan.noVideo") : t("plan.videoFiles", { n: p.footage.video_files, mb: p.footage.total_megabytes })}
        </span>
      </div>
    </div>
  );
}

function Tools({ caps, t }: { caps: Capability[]; t: T }) {
  return (
    <section className="card p-3">
      <h2 className="m-0 mb-2 text-[14px] font-semibold">{t("plan.tools")}</h2>
      <div className="flex flex-col gap-1">
        {caps.map((c) => (
          <div key={c.id} className="flex items-start gap-3">
            <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${CAP_STYLE[c.state].dot}`} />
            <span className="w-[210px] shrink-0 font-semibold">{t(`plan.cap.${c.id}` as TKey)}</span>
            <span className={`w-[80px] shrink-0 ${CAP_STYLE[c.state].text}`}>{t(`plan.capState.${c.state}`)}</span>
            <span className="min-w-0 break-words text-mute">{c.detail}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ transcripts
function Transcripts({ parts, t }: { parts: PartTranscriptStatus[]; t: T }) {
  return (
    <section className="card p-3">
      <h2 className="m-0 mb-2 text-[14px] font-semibold">{t("plan.transcripts")}</h2>
      <div className="flex flex-col gap-3">
        {parts.map((p) => <TranscriptCard key={p.part_id} part={p} t={t} />)}
      </div>
    </section>
  );
}

function TranscriptCard({ part: p, t }: { part: PartTranscriptStatus; t: T }) {
  const projectId = useApp((s) => s.current?.project.project_id);
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<TranscriptDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const stateColor = p.state === "done" ? "text-ok" : p.state === "stale" ? "text-warn" : "text-mute";

  async function toggle() {
    if (!open && !detail && projectId) {
      try {
        setDetail(await api.partTranscript(projectId, p.part_id));
        setError(null);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }
    setOpen(!open);
  }

  return (
    <div className="rounded-lg bg-bg p-2">
      <div className="flex items-center gap-2">
        <span className="font-semibold">{t("seg.part", { n: p.order_index + 1 })} · {p.name}</span>
        <span className={`ml-auto ${stateColor}`}>{t(`plan.tstate.${p.state}`)}</span>
      </div>
      {p.state !== "missing" && (
        <>
          <div className="text-mute">
            {t("plan.tinfo", { lang: p.language ?? "?", words: p.word_count, duration: mmss(p.duration_seconds ?? 0), safe: p.safe_gap_count })}
            {p.model ? ` · ${p.model}` : ""}
          </div>
          <div className="flex flex-wrap gap-x-4">
            {p.alignment_quality && <span className={p.alignment_quality === "good" ? "text-ok" : "text-warn"}>{t(`plan.tquality.${p.alignment_quality}` as TKey)}</span>}
            {p.low_confidence_words > 0 && <span className="text-warn">{t("plan.tlow", { n: p.low_confidence_words })}</span>}
          </div>
          {p.script_preview && !open && <p className="mb-0 mt-1 whitespace-pre-line text-mute">{p.script_preview}</p>}
          <button className="mt-1 cursor-pointer border-0 bg-transparent p-0 text-accent" onClick={() => void toggle()}>{open ? t("plan.thide") : t("plan.tshow")}</button>
          {error && <div role="alert" className="text-err">{error}</div>}
          {open && detail && <FullText detail={detail} t={t} />}
          {open && !detail && !error && <div className="text-mute">{t("plan.tloading")}</div>}
        </>
      )}
    </div>
  );
}

function FullText({ detail, t }: { detail: TranscriptDetail; t: T }) {
  const safeSentenceEnds = new Set(detail.alignment.gaps.filter((g) => g.silence_confirmed && g.sentence_end).map((g) => g.after_word_id));
  return (
    <div className="mt-2">
      <div className="mb-1 text-mute">{t("plan.tlegend")}</div>
      <div className="max-h-72 overflow-auto rounded-lg border border-line bg-panel p-2 leading-7" style={{ userSelect: "text" }}>
        {detail.transcript.words.map((w) => (
          <span key={w.word_id}>
            <span className={w.probability < 0.5 ? "rounded bg-warn/25 px-0.5 text-warn" : ""} title={`${w.start_seconds.toFixed(2)}–${w.end_seconds.toFixed(2)} s · p=${w.probability.toFixed(2)}`}>{w.text}</span>
            {safeSentenceEnds.has(w.word_id) ? <span className="mx-1 text-accent">|</span> : " "}
          </span>
        ))}
      </div>
    </div>
  );
}
