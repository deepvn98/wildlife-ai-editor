import { useEffect, useRef, useState, type ReactElement } from "react";
import { CircleAlert, CircleCheck, CircleMinus, Copy, Check } from "lucide-react";
import { api } from "../services/api";
import { useApp } from "../stores/appStore";
import { useT, type TKey } from "../i18n";

type T = ReturnType<typeof useT>;
/* eslint-disable @typescript-eslint/no-explicit-any */
type Data = Record<string, any>;

export function mmss(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
const n1 = (x: number) => (Math.round(x * 10) / 10).toString();

/** Fetches and shows the saved result of one pipeline stage. */
export default function StageOutput({ stage, version }: { stage: string; version: string | null | undefined }) {
  const projectId = useApp((s) => s.current?.project.project_id);
  const t = useT();
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const body = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!projectId) return;
    let alive = true;
    api.stageOutput(projectId, stage).then((d) => { if (alive) { setData(d); setError(null); } }).catch((e) => { if (alive) setError(e instanceof Error ? e.message : String(e)); });
    return () => { alive = false; };
  }, [projectId, stage, version]);

  if (error) return <div className="text-err">{error}</div>;
  if (!data) return <div className="text-mute">…</div>;
  if (Object.keys(data).length === 0) return <div className="text-mute">{t("plan.v.none")}</div>;
  const View = VIEWS[stage];
  return (
    <div className="mt-2 rounded-lg border border-line bg-bg p-3">
      <CopyBar target={body} json={data} />
      <div ref={body}>{View ? <View d={data} t={t} /> : <pre className="m-0 whitespace-pre-wrap text-mute">{JSON.stringify(data, null, 1).slice(0, 1500)}</pre>}</div>
    </div>
  );
}

/** Copy the result: the text as shown, or the full saved JSON (what Claude and the application actually stored). */
function CopyBar({ target, json }: { target: React.RefObject<HTMLDivElement | null>; json: Data }) {
  const t = useT();
  const [done, setDone] = useState<"text" | "json" | null>(null);
  async function copy(kind: "text" | "json") {
    const text = kind === "json" ? JSON.stringify(json, null, 2) : (target.current?.innerText ?? "");
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");  // fallback when the clipboard API is not allowed
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    setDone(kind);
    window.setTimeout(() => setDone(null), 1800);
  }
  return (
    <div className="mb-2 flex flex-wrap items-center justify-end gap-2">
      {done && <span role="status" className="text-ok">{t("plan.copy.done")}</span>}
      <button className="btn" onClick={() => void copy("text")}>{done === "text" ? <Check size={13} /> : <Copy size={13} />} {t("plan.copy.text")}</button>
      <button className="btn" onClick={() => void copy("json")}>{done === "json" ? <Check size={13} /> : <Copy size={13} />} {t("plan.copy.json")}</button>
    </div>
  );
}

function Model({ prov, t }: { prov?: Data; t: T }) {
  return prov?.model ? <div className="text-mute">{t("plan.v.model", { model: `${prov.model} · ${prov.effort}` })}</div> : null;
}

// ------------------------------------------------------------------ story
function Story({ d, t }: { d: Data; t: T }) {
  const sm = d.story_map as Data;
  const beats = Object.values(d.beats as Record<string, Data[]>).flat();
  return (
    <div className="flex flex-col gap-2">
      <Model prov={sm.analysis_provenance} t={t} />
      <div><span className="text-mute">{t("plan.v.logline")}: </span>{sm.logline}</div>
      <div><span className="text-mute">{t("plan.v.question")}: </span>{sm.central_question}</div>
      <div className="font-semibold">{t("plan.v.beats", { n: beats.length })}</div>
      <div className="max-h-60 overflow-auto">
        {beats.map((b) => (
          <div key={b.beat_id} className="flex gap-2 border-b border-line py-1">
            <span className="w-[34px] shrink-0 text-accent">{b.beat_id}</span>
            <span className="w-[78px] shrink-0 text-mute">{mmss(b.source_audio_start_seconds)}–{mmss(b.source_audio_end_seconds)}</span>
            <span className="w-[110px] shrink-0 text-mute">{b.pacing_class} · {b.tension_level}/5</span>
            <span className="min-w-0 flex-1">{b.story_purpose}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ pauses
function Pacing({ d, t }: { d: Data; t: T }) {
  const plans = Object.values(d.plans as Record<string, Data | null>).filter(Boolean) as Data[];
  return (
    <div className="flex flex-col gap-3">
      {plans.map((p) => (
        <div key={p.part_id}>
          <Model prov={p.analysis_provenance} t={t} />
          <div className="font-semibold">{t("seg.part", { n: p.order_index + 1 })}: {t("plan.v.pauses", { n: p.pauses.length, sec: n1(p.proposed_added_duration_seconds), groups: p.grouped_boundaries?.length ?? 0, gap: p.rule?.sentence_gap_seconds ?? 5.5 })}</div>
          <div className="text-mute">{t("plan.v.edited", { src: mmss(p.source_duration_seconds), edited: mmss(p.proposed_edited_duration_seconds) })}</div>
          {p.pauses.map((x: Data) => (
            <div key={x.pause_id} className="flex gap-2 border-b border-line py-1">
              <span className="w-[56px] shrink-0 text-mute">{mmss(x.anchor_source_seconds)}</span>
              <span className="w-[48px] shrink-0 text-accent">+{n1(x.additional_pause_seconds)}s</span>
              <span className="w-[150px] shrink-0 text-mute">{x.kind === "grouped" ? t("plan.v.grouped") : t("plan.v.sentenceGap")} → {n1(x.resulting_gap_seconds)}s</span>
              <span className="min-w-0 flex-1">{x.editorial_purpose}</span>
            </div>
          ))}
          {p.validation_notes?.length > 0 && <div className="text-warn">{p.validation_notes.map((n: Data) => n.detail).join(" ")}</div>}
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ footage
function Footage({ d, t }: { d: Data; t: T }) {
  const parts = Object.values(d.parts as Record<string, Data | null>).filter(Boolean) as Data[];
  return (
    <div className="flex flex-col gap-3">
      {parts.map((p) => (
        <div key={p.part_id}>
          <div className="font-semibold">{t("seg.part", { n: p.order_index + 1 })}: {t("plan.v.clips", { n: p.totals.clips, usable: n1(p.totals.usable_seconds), total: n1(p.totals.total_seconds) })}</div>
          <div className="max-h-64 overflow-auto">
            {p.clips.map((c: Data) => (
              <div key={c.clip_id} className="flex gap-2 border-b border-line py-1">
                <span className="w-[120px] shrink-0 truncate text-mute" title={c.relpath}>{c.relpath}</span>
                <span className="w-[46px] shrink-0 text-mute">{n1(c.duration_seconds)}s</span>
                <span className="w-[56px] shrink-0 text-accent">{c.analysis?.shot_type ?? "—"}</span>
                <span className="min-w-0 flex-1">
                  {c.analysis ? `${c.analysis.subject} — ${c.analysis.action}` : c.status}
                  {c.analysis?.moments?.length > 0 && <span className="block text-mute">{t("plan.v.moments", { n: c.analysis.moments.length })}: {c.analysis.moments.map((m: Data) => `${m.phase}${m.usable ? "" : "✗"}`).join(" → ")}</span>}
                </span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ edited voice
function Voice({ d, t }: { d: Data; t: T }) {
  const parts = Object.values(d.parts as Record<string, Data | null>).filter(Boolean) as Data[];
  return (
    <div className="flex flex-col gap-2">
      {parts.map((p) => (
        <div key={p.part_id}>
          <div className="font-semibold">{t("seg.part", { n: p.order_index + 1 })}: {t("plan.v.edited", { src: mmss(p.source_duration_seconds), edited: mmss(p.edited_duration_seconds) })}</div>
          <div className="text-ok">{p.verification?.narration_bit_exact && p.verification?.duration_matches ? t("plan.v.verified") : ""}</div>
          <div className="break-all text-mute">{p.rendered_file}</div>
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ picture plan with a timeline bar
function Visual({ d, t }: { d: Data; t: T }) {
  const plan = d.plan as Data;
  const total = plan.total_duration_seconds || 1;
  const pct = (x: number) => `${(x / total) * 100}%`;
  const slots = plan.unfilled_slots as Data[];
  return (
    <div className="flex flex-col gap-2">
      <Model prov={plan.analysis_provenance} t={t} />
      <div>{t("plan.v.coverage", { filled: n1(plan.totals.filled_seconds), empty: n1(plan.totals.unfilled_seconds), pct: plan.totals.coverage_percent })}</div>
      <div className="relative h-7 w-full overflow-hidden rounded-md border border-line bg-card2" role="img" aria-label="timeline">
        {plan.shots.map((s: Data) => <div key={s.shot_id} className="absolute top-0 h-full bg-accent-strong" title={`${mmss(s.project_start_seconds)}–${mmss(s.project_end_seconds)} · ${s.phase ?? ""} · ${s.continuity_notes}`} style={{ left: pct(s.project_start_seconds), width: pct(s.project_end_seconds - s.project_start_seconds) }} />)}
        {slots.map((u, i) => <div key={i} className="absolute top-0 h-full bg-err/45" title={`${mmss(u.project_start_seconds)}–${mmss(u.project_end_seconds)} · ${u.desired_visual}`} style={{ left: pct(u.project_start_seconds), width: pct(u.duration_seconds) }} />)}
        {plan.pauses.map((p: Data) => <div key={p.pause_id + p.part_id} className="absolute top-0 h-2 bg-warn" style={{ left: pct(p.project_start_seconds), width: pct(p.project_end_seconds - p.project_start_seconds) }} />)}
      </div>
      <div className="flex gap-4 text-mute">
        <span><span className="mr-1 inline-block h-2 w-3 bg-accent-strong align-middle" />{t("plan.v.legendShot")}</span>
        <span><span className="mr-1 inline-block h-2 w-3 bg-err/45 align-middle" />{t("plan.v.legendEmpty")}</span>
        <span><span className="mr-1 inline-block h-2 w-3 bg-warn align-middle" />{t("plan.v.legendPause")}</span>
        <span className="ml-auto">{mmss(total)}</span>
      </div>
      {slots.length > 0 && (
        <>
          <div className="mt-1 font-semibold">{t("plan.v.slots", { n: slots.length })}</div>
          <div className="max-h-44 overflow-auto">
            {slots.map((u, i) => (
              <div key={i} className="flex gap-2 border-b border-line py-1">
                <span className="w-[96px] shrink-0 text-mute">{mmss(u.project_start_seconds)}–{mmss(u.project_end_seconds)}</span>
                <span className="w-[40px] shrink-0 text-err">{n1(u.duration_seconds)}s</span>
                <span className="min-w-0 flex-1">{u.desired_visual}</span>
              </div>
            ))}
          </div>
        </>
      )}
      {Array.isArray(plan.approval_requests) && plan.approval_requests.length > 0 && (
        <div className="rounded-md border border-warn p-2">
          <div className="font-semibold text-warn">{t("plan.v.conflicts", { n: plan.approval_requests.length })}</div>
          {plan.approval_requests.map((r: Data, i: number) => <div key={i} className="mt-1">{r.reason}</div>)}
        </div>
      )}
      {Array.isArray(plan.footage_report) && plan.footage_report.length > 0 && <FootageTable rows={plan.footage_report as Data[]} t={t} />}
    </div>
  );
}

/** Every footage file after planning: used (where, which voice sentences) or not used, and WHO decided it and why. */
function FootageTable({ rows, t }: { rows: Data[]; t: T }) {
  const [filter, setFilter] = useState<"all" | "used" | "unused" | "unusable">("all");
  const [kind, setKind] = useState<"all" | "own" | "stock">("all");
  const shown = rows.filter((r) => (filter === "all" || r.status === filter) && (kind === "all" || r.kind === kind));
  const used = rows.filter((r) => r.status === "used").length;
  const why = (r: Data): string => {
    if (r.status === "used") return "";
    const key = `plan.v.reason.${r.reason_code}` as TKey;
    const text = t(key, { reason: r.reason ?? "" });
    return text === key ? (r.reason ?? "") : text;
  };
  return (
    <div className="mt-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{t("plan.v.footageTitle", { used, total: rows.length })}</span>
        {(["all", "used", "unused", "unusable"] as const).map((f) => <button key={f} className={`btn ${filter === f ? "btn-primary" : ""}`} onClick={() => setFilter(f)}>{t(`plan.v.f.${f}` as TKey)}</button>)}
        <span className="text-mute">|</span>
        {(["all", "own", "stock"] as const).map((k) => <button key={k} className={`btn ${kind === k ? "btn-primary" : ""}`} onClick={() => setKind(k)}>{k === "all" ? t("plan.v.f.all") : k === "own" ? "Own" : "Stock"}</button>)}
      </div>
      <div className="mt-1 max-h-72 overflow-auto rounded-md border border-line">
        <table className="w-full border-collapse text-left">
          <thead className="sticky top-0 bg-card2 text-mute">
            <tr><th className="p-1">{t("plan.v.colFile")}</th><th className="p-1">{t("plan.v.colKind")}</th><th className="p-1">{t("plan.v.colStatus")}</th><th className="p-1">{t("plan.v.colWhere")}</th><th className="p-1">{t("plan.v.colSent")}</th><th className="p-1">{t("plan.v.colWhy")}</th></tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.part_id + r.clip_id} className="border-t border-line align-top">
                <td className="max-w-[220px] break-all p-1" title={r.path}>{r.own_order ? `${r.own_order}. ` : ""}{r.file_name}</td>
                <td className="p-1">{r.kind === "own" ? "Own" : "Stock"}</td>
                <td className={`p-1 ${r.status === "used" ? "text-ok" : r.status === "unusable" ? "text-err" : "text-warn"}`}>{t(`plan.v.s.${r.status}` as TKey)}</td>
                <td className="p-1">{(r.uses ?? []).map((u: Data) => <div key={u.shot_id}>{mmss(u.project_start_seconds)}–{mmss(u.project_end_seconds)}</div>)}</td>
                <td className="p-1">{(r.uses ?? []).map((u: Data) => <div key={u.shot_id}>{u.sentences.length ? (u.sentences.length > 1 ? `${u.sentences[0]}–${u.sentences[u.sentences.length - 1]}` : u.sentences[0]) : "–"}</div>)}</td>
                <td className="p-1">{why(r)}{r.decided_by && r.status !== "used" ? <span className="ml-1 text-mute">[{t(`plan.v.by.${r.decided_by}` as TKey)}]</span> : null}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ action sequences
const VERIFY_STYLE: Record<string, string> = { same_event_confirmed: "text-ok", same_event_likely: "text-mute", unverified: "text-warn" };

function Sequences({ d, t }: { d: Data; t: T }) {
  const parts = Object.values(d.parts as Record<string, Data | null>).filter(Boolean) as Data[];
  return (
    <div className="flex flex-col gap-3">
      {parts.map((p) => (
        <div key={p.part_id}>
          <Model prov={p.analysis_provenance} t={t} />
          <div className="font-semibold">{t("seg.part", { n: p.order_index + 1 })}: {t("plan.v.sequences", { n: p.sequences.length, moments: p.usable_moments, left: p.unassigned_moment_ids.length })}</div>
          {p.overall_note && <div className="text-mute">{p.overall_note}</div>}
          {p.sequences.map((q: Data) => (
            <div key={q.sequence_id} className="mt-2 rounded-md border border-line p-2">
              <div><span className="font-semibold">{q.title}</span> <span className="text-mute">· {q.kind} · {q.beat_ids.join(", ")}</span></div>
              <div className={VERIFY_STYLE[q.event_verification] ?? "text-mute"}>{t(`plan.v.verify.${q.event_verification}` as TKey)}{q.verification_note ? ` — ${q.verification_note}` : ""}</div>
              <div className="mt-1 flex flex-wrap items-center gap-1 text-mute">
                {q.steps.map((s: Data, i: number) => (
                  <span key={s.step} className="inline-flex items-center gap-1">
                    {i > 0 && <span>→</span>}
                    <span className={`rounded border border-line px-1.5 ${s.role === "main_action" ? "text-accent" : ""}`} title={s.note}>{s.phase} ×{s.moment_ids.length}</span>
                  </span>
                ))}
              </div>
              {q.missing_phases.length > 0 && <div className="text-warn">{t("plan.v.missing")}: {q.missing_phases.map((m: Data) => `${m.phase} (${m.note})`).join("; ")}</div>}
              {q.warnings.length > 0 && <div className="text-warn">{q.warnings.join(" · ")}</div>}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ sequence review
const SEVERITY_STYLE: Record<string, string> = { major: "text-err", warn: "text-warn", info: "text-mute" };

function SequenceReview({ d, t }: { d: Data; t: T }) {
  const r = d.report as Data;
  return (
    <div className="flex flex-col gap-2">
      <Model prov={r.analysis_provenance} t={t} />
      <div className="font-semibold">{t(`plan.v.verdict.${r.verdict}` as TKey)} <span className="font-normal text-mute">({t("plan.v.issueCounts", { major: r.counts.major, warn: r.counts.warn, info: r.counts.info })})</span></div>
      <div>{r.summary}</div>
      {r.issues.map((i: Data) => (
        <div key={i.issue_id} className="flex items-start gap-2 border-t border-line pt-1">
          {i.severity === "major" ? <CircleAlert size={14} className="mt-0.5 shrink-0 text-err" /> : i.severity === "warn" ? <CircleMinus size={14} className="mt-0.5 shrink-0 text-warn" /> : <CircleCheck size={14} className="mt-0.5 shrink-0 text-mute" />}
          <span className="min-w-0 flex-1">
            <span className={SEVERITY_STYLE[i.severity]}>{i.type}</span> <span className="text-mute">({i.shot_ids.join(", ")})</span>
            <span className="block">{i.detail}</span>
            <span className="block text-mute">{t("plan.v.suggestion")}: {i.suggestion}</span>
          </span>
        </div>
      ))}
      <div className="text-mute">{t("plan.v.reviewNote")}</div>
    </div>
  );
}

// ------------------------------------------------------------------ validation, approval, Premiere
function Validate({ d, t }: { d: Data; t: T }) {
  const r = d.report as Data;
  return (
    <div className="flex flex-col gap-1">
      <div className="font-semibold">{t("plan.v.checks", { passed: r.summary.passed, warn: r.summary.warnings, failed: r.summary.failed })}</div>
      {r.checks.map((c: Data) => (
        <div key={c.id} className="flex items-start gap-2">
          {c.status === "pass" ? <CircleCheck size={14} className="mt-0.5 shrink-0 text-ok" /> : c.status === "warn" ? <CircleMinus size={14} className="mt-0.5 shrink-0 text-warn" /> : <CircleAlert size={14} className="mt-0.5 shrink-0 text-err" />}
          <span className={c.status === "fail" ? "text-err" : "text-mute"}>{c.detail}</span>
        </div>
      ))}
    </div>
  );
}

function Review({ d, t }: { d: Data; t: T }) {
  return <div className="text-ok">{t("plan.v.approved")} <span className="text-mute">({d.approval.approved_at})</span></div>;
}

function Execute({ d, t }: { d: Data; t: T }) {
  const e = d.execution as Data;
  return (
    <div className="flex flex-col gap-1">
      <div className="text-ok">{t("plan.v.premiere", { name: e.sequence_name, clips: e.clips_placed, voices: e.voices_placed, markers: e.markers_added })}</div>
      <div className="break-all text-mute">{e.prproj_path}</div>
      {e.warnings?.length > 0 && <div className="text-warn">{e.warnings.join(" · ")}</div>}
    </div>
  );
}

const VIEWS: Record<string, (p: { d: Data; t: T }) => ReactElement> = {
  story_map: Story, pacing_pass_a: Pacing, pacing_pass_b: Pacing, footage_index: Footage, voice_timeline: Voice, action_sequence: Sequences, visual_plan: Visual,
  sequence_review: SequenceReview, validate: Validate, review: Review, execute: Execute,
};
