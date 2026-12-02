import { useCallback, useEffect, useRef, useState } from "react";
import { AudioLines, CircleAlert, CircleCheck, Loader2, Play, Trash2, TriangleAlert, Wand2 } from "lucide-react";
import { Elapsed, fmtDuration } from "./Elapsed";
import { api, ApiError } from "../services/api";
import { useApp } from "../stores/appStore";
import { useT, type TKey } from "../i18n";
import type { SfxStatus, TaskInfo } from "../types/api";

type Busy = "analyse" | "tag" | "apply" | "remove" | null;

/** Auto SFX: analyse the locked timeline on this machine, plan SFX + Ambience, write them to Premiere on their own tracks, take them out again. Needs a verified Picture Lock. */
export default function AutoSfxCard() {
  const projectId = useApp((s) => s.current?.project.project_id);
  const t = useT();
  const [st, setSt] = useState<SfxStatus | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [task, setTask] = useState<TaskInfo | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const load = useCallback(async () => {
    if (!projectId) return;
    try { setSt(await api.sfx(projectId)); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  }, [projectId]);

  useEffect(() => { void load(); return () => window.clearTimeout(timer.current); }, [load]);
  useEffect(() => {                                                 // the Picture Lock card locked / checked / re-locked: this card's own status is stale until it reloads
    const again = () => { void load(); };
    window.addEventListener("pictureLock:changed", again);
    return () => window.removeEventListener("pictureLock:changed", again);
  }, [load]);
  useEffect(() => {
    if (st?.job && !busy) { setBusy(st.job.kind === "sfx_tags" ? "tag" : "analyse"); setTask({ ...(st.job as TaskInfo) }); poll(st.job.id); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [st?.job?.id]);

  function fail(e: unknown) {
    setErr(e instanceof ApiError ? `${e.message}` : e instanceof Error ? e.message : String(e));
  }

  function poll(id: string) {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(async () => {
      try {
        const info = await api.task(id);
        setTask(info);
        if (info.state === "queued" || info.state === "running") return poll(id);
        setBusy(null);
        if (info.state === "failed") setErr(info.error?.message ?? "failed");
        else if (info.state === "done") setDone(info.kind === "sfx_tags" ? t("asfx.tagsReady") : t("asfx.planReady"));
        await load();
      } catch (e) { setBusy(null); fail(e); }
    }, 1500);
  }

  async function analyse() {
    if (!projectId || busy) return;
    setBusy("analyse"); setErr(null); setDone(null);
    try { const job = await api.sfxAnalyse(projectId); setTask(job); poll(job.id); } catch (e) { setBusy(null); fail(e); }
  }
  async function tagNarration() {
    if (!projectId || busy) return;
    setBusy("tag"); setErr(null); setDone(null);
    try { const job = await api.sfxTagNarration(projectId); setTask(job); poll(job.id); } catch (e) { setBusy(null); fail(e); }
  }
  async function apply() {
    if (!projectId || busy) return;
    if (!window.confirm(t("asfx.applyConfirm"))) return;
    setBusy("apply"); setErr(null); setDone(null);
    try { await api.sfxApply(projectId); setDone(t("asfx.applied")); await load(); } catch (e) { fail(e); await load(); } finally { setBusy(null); }
  }
  async function remove() {
    if (!projectId || busy) return;
    if (!window.confirm(t("asfx.removeConfirm"))) return;
    setBusy("remove"); setErr(null); setDone(null);
    try { const r = await api.sfxRemove(projectId); setDone(t("asfx.removed", { n: r.removed })); await load(); } catch (e) { fail(e); } finally { setBusy(null); }
  }

  const plan = st?.plan;
  const lock = st?.lock;
  const problems = st?.problems ?? [];
  const stats = plan?.stats;
  const nar = st?.narration;
  const narLast = nar?.last_plan;
  const progress = task && (task.state === "running" || task.state === "queued") ? Math.round(task.progress * 100) : null;

  return (
    <section className="card p-3" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2">
        <AudioLines size={15} className="text-accent" />
        <h2 className="m-0 text-[14px] font-semibold">{t("asfx.title")}</h2>
        {busy && <span className="rounded-full bg-card2 px-2 py-0.5 text-[12px] font-semibold text-accent"><Loader2 size={12} className="mr-1 inline animate-spin" />{t(`asfx.busy.${busy}` as TKey)}{progress !== null ? ` ${progress}%` : ""}</span>}
        <div className="ml-auto flex flex-wrap gap-2">
          {nar && !nar.complete && nar.total > 0 && <button className="btn" disabled={!!busy} title={t("asfx.tagHelp")} onClick={() => void tagNarration()}><Wand2 size={14} /> {t("asfx.tag")}</button>}
          <button className="btn" disabled={!!busy || !st?.locked || problems.length > 0} onClick={() => void analyse()}><Wand2 size={14} /> {t("asfx.analyse")}</button>
          <button className="btn" disabled={!!busy || !plan?.current} onClick={() => void apply()}><Play size={14} /> {t("asfx.apply")}</button>
          <button className="btn" disabled={!!busy || !st?.applied} onClick={() => void remove()}><Trash2 size={14} /> {t("asfx.remove")}</button>
        </div>
      </div>
      <p className="m-0 mt-1 text-mute">{t("asfx.sub")}</p>
      {nar && nar.total > 0 && (
        <p className={`m-0 mt-1 ${nar.complete ? "text-mute" : "text-warn"}`}>{t("asfx.narration", { n: nar.present, total: nar.total })}{!nar.complete && ` · ${t("asfx.narrationVision")}`}</p>
      )}
      {(busy === "analyse" || busy === "tag") && task?.message && <p className="m-0 mt-1 text-mute">{task.message}</p>}
      {(busy === "analyse" || busy === "tag") && task && (task.state === "running" || task.state === "queued") && (
        <p className="m-0 mt-1 text-mute">{t("plan.timeRunning")} <Elapsed since={task.created_at} />{task.progress >= 0.05 && task.progress < 0.99 && <span> · {t("asfx.remaining")} ~{fmtDuration(((Date.now() / 1000 - task.created_at) / task.progress) * (1 - task.progress))}</span>}</p>
      )}

      {st && !st.locked && <p className="mb-0 mt-2 flex items-center gap-2 text-warn"><TriangleAlert size={14} /> {t("asfx.needLock")}</p>}
      {problems.length > 0 && (
        <ul className="mb-0 mt-2 list-disc pl-5 text-warn">{problems.map((p) => <li key={p.code}>{p.message}</li>)}</ul>
      )}
      {err && <div role="alert" className="mt-2 flex items-start gap-2 text-err"><CircleAlert size={15} className="mt-0.5 shrink-0" /><span className="break-words">{err}</span></div>}
      {done && !err && <div className="mt-2 flex items-center gap-2 text-ok"><CircleCheck size={14} /> {done}</div>}

      {lock && (
        <div className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2">
          <Row k={t("asfx.footageClips")} v={String(lock.footage_clips)} />
          <Row k={t("asfx.analysedClips")} v={`${lock.analysed_clips} / ${lock.footage_clips}`} warn={lock.analysed_clips < lock.footage_clips} />
          {lock.analysed_clips < lock.footage_clips && <Row k={t("asfx.estimate")} v={t("asfx.minutes", { n: lock.estimated_analysis_minutes })} />}
        </div>
      )}

      {narLast && (
        <div className="mt-2 rounded-lg bg-bg p-2 text-mute">
          <div>{narLast.used ? t("asfx.narUsed", { s: Math.round(narLast.covered_seconds) }) : t("asfx.narNotUsed")} · {t("asfx.narEffects", { k: narLast.effects.kept ?? 0, a: narLast.effects.added, r: narLast.effects.removed })}{narLast.candidates > 0 ? ` · ${t("asfx.narCandidates", { n: narLast.candidates })}` : ""}</div>
          {Object.entries(narLast.parts ?? {}).filter(([, v]) => v.voice !== "verified" || v.tags !== "present").map(([k, v]) => <div key={k} className="text-warn">{k}: {v.why || t("asfx.narNotUsed")}</div>)}
        </div>
      )}

      {plan && stats && (
        <div className="mt-2 rounded-lg bg-bg p-2">
          <div className="font-semibold">{t("asfx.planTitle", { v: plan.version })}{plan.current ? "" : ` · ${t("asfx.planOld")}`}</div>
          <div className="mt-1 grid gap-x-6 gap-y-0.5 sm:grid-cols-2">
            {Object.entries(stats.cues).map(([role, n]) => <Row key={role} k={t(`asfx.role.${role}` as TKey)} v={`${n} · ${stats.seconds[role]} s`} />)}
          </div>
          {plan.notes.length > 0 && <ul className="mb-0 mt-1 list-disc pl-5 text-warn">{plan.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
          {plan.gaps.length > 0 && <div className="mt-1 text-warn">{t("asfx.gaps", { n: plan.gaps.length })}</div>}
          <div className="mt-1 text-mute">{t("asfx.skipped", { n: plan.skipped_count })}</div>
        </div>
      )}

      {st?.applied && (
        <div className="mt-2 rounded-lg bg-bg p-2">
          <div className="flex items-center gap-2 font-semibold text-ok"><CircleCheck size={14} /> {t("asfx.appliedTitle", { n: st.applied.clips_in_premiere })}</div>
          {st.applied.voice?.enabled && (
            <div className={(st.applied.voice.clips ?? 0) > 0 ? "text-mute" : "text-warn"}>
              {(st.applied.voice.clips ?? 0) > 0 ? t("asfx.voiceSet", { n: st.applied.voice.clips ?? 0, db: st.applied.voice.gain_db ?? 0 }) : t("asfx.voiceNotSet", { why: st.applied.voice.note ?? st.applied.voice.error ?? "" })}
            </div>
          )}
          <div className="text-mute">{t("asfx.notSaved")}</div>
          {!st.applied.picture_still_valid && <div className="text-warn">{t("asfx.pictureChanged")}</div>}
        </div>
      )}

      {plan && (
        <details className="mt-2 text-mute">
          <summary className="cursor-pointer">{t("asfx.limits")}</summary>
          <ul className="m-0 list-disc pl-5">{plan.limits.map((l) => <li key={l}>{l}</li>)}</ul>
        </details>
      )}
    </section>
  );
}

function Row({ k, v, warn }: { k: string; v: string; warn?: boolean }) {
  return (
    <div className="flex gap-2">
      <span className="text-mute">{k}:</span>
      <span className={`min-w-0 break-words font-medium ${warn ? "text-warn" : ""}`}>{v}</span>
    </div>
  );
}
