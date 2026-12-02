import { useCallback, useEffect, useState } from "react";
import { CircleAlert, CircleCheck, Loader2, Lock, RefreshCw, ScanSearch, TriangleAlert } from "lucide-react";
import { api } from "../services/api";
import { useApp } from "../stores/appStore";
import { basename } from "./ui";
import { useT, type TKey } from "../i18n";
import type { PictureLockError, PictureLockResult, PictureLockState, PictureLockStatus } from "../types/api";

type Op = "lock" | "check" | "relock";

const STATE_COLOR: Record<PictureLockState, string> = {
  "Not Locked": "text-mute", Reading: "text-accent", Locked: "text-ok", "Timeline Changed": "text-warn", "Lock Failed": "text-err",
};

function fmtTime(iso?: string | null) {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

/** Picture Lock: lock the picture of the Premiere timeline, check it again on demand, re-lock as a new version. Reads Premiere only; no polling. */
export default function PictureLockCard() {
  const projectId = useApp((s) => s.current?.project.project_id);
  const t = useT();
  const [st, setSt] = useState<PictureLockStatus | null>(null);
  const [busy, setBusy] = useState<Op | null>(null);
  const [fail, setFail] = useState<PictureLockError | null>(null);

  const load = useCallback(async () => {
    if (!projectId) return;
    try {
      setSt(await api.pictureLock(projectId));
    } catch (e) {
      setFail({ code: "generic", message: e instanceof Error ? e.message : String(e) });
    }
  }, [projectId]);

  // Stored state only: opening the page never reads Premiere.
  useEffect(() => { void load(); }, [load]);

  async function run(op: Op, allowTarget = false) {
    if (!projectId || busy) return;
    setBusy(op);
    setFail(null);
    try {
      const r: PictureLockResult = op === "lock" ? await api.pictureLockLock(projectId) : op === "check" ? await api.pictureLockCheck(projectId) : await api.pictureLockRelock(projectId, allowTarget);
      setSt(r.status);
      window.dispatchEvent(new Event("pictureLock:changed"));     // the Auto SFX card shows the lock too: it reloads its own status
      if (!r.ok && r.error) {
        if (op === "relock" && r.error.details?.can_confirm_target_change && !allowTarget && window.confirm(t("pl.targetConfirm"))) {
          setBusy(null);
          return void run("relock", true);
        }
        setFail(r.error);
      }
    } catch (e) {
      setFail({ code: "generic", message: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(null);
    }
  }

  const state: PictureLockState = busy ? "Reading" : st?.state ?? "Not Locked";
  const lock = st?.lock;
  const err = fail ?? (st?.state === "Lock Failed" ? st.error : null);
  const errText = err ? (translateErr(err, t)) : "";
  const blockers: { code: string; message: string }[] = (err?.details?.blockers as any[]) ?? [];
  const diff = st?.last_check?.result === "CHANGED" ? st.last_check.difference : undefined;

  return (
    <section className="card p-3" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2">
        <Lock size={15} className="text-accent" />
        <h2 className="m-0 text-[14px] font-semibold">{t("pl.title")}</h2>
        <span className={`rounded-full bg-card2 px-2 py-0.5 text-[12px] font-semibold ${STATE_COLOR[state]}`}>
          {busy && <Loader2 size={12} className="mr-1 inline animate-spin" />}{t(`pl.state.${state}` as TKey)}
        </span>
        <div className="ml-auto flex flex-wrap gap-2">
          {!lock && <button className="btn" disabled={!!busy} onClick={() => void run("lock")}><Lock size={14} /> {t("pl.lock")}</button>}
          {lock && <button className="btn" disabled={!!busy} onClick={() => void run("check")}><ScanSearch size={14} /> {t("pl.check")}</button>}
          {lock && <button className="btn" disabled={!!busy} title={t("pl.relockHint")} onClick={() => { if (window.confirm(t("pl.relockConfirm"))) void run("relock"); }}><RefreshCw size={14} /> {t("pl.relock")}</button>}
        </div>
      </div>
      <p className="m-0 mt-1 text-mute">{t("pl.sub")}</p>

      {!lock && !err && !busy && <p className="mb-0 mt-2 text-mute">{t("pl.notLockedText")}</p>}

      {err && (
        <div role="alert" className="mt-2 flex flex-col gap-1 text-err">
          <div className="flex items-start gap-2"><CircleAlert size={15} className="mt-0.5 shrink-0" /><span className="break-words">{t("pl.failedTitle", { msg: errText })}</span></div>
          {blockers.length > 0 && (
            <div className="ml-6">
              <div className="text-mute">{t("pl.blockers")} ({(err.details?.count as number) ?? blockers.length})</div>
              <ul className="m-0 max-h-40 list-disc overflow-auto pl-5 text-mute">{blockers.slice(0, 12).map((b, i) => <li key={i} className="break-words">{b.message}</li>)}</ul>
            </div>
          )}
        </div>
      )}

      {lock && (
        <div className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2">
          <Row k={t("pl.project")} v={lock.project_name ?? basename(lock.project_path)} title={lock.project_path} />
          <Row k={t("pl.sequence")} v={lock.sequence_name} title={lock.sequence_id} />
          <Row k={t("pl.lockedAt")} v={fmtTime(lock.locked_at)} />
          <Row k={t("pl.version")} v={`v${lock.version}${lock.fps ? ` · ${lock.fps.text} fps` : ""}`} />
          <Row k={t("pl.clips")} v={String(lock.counts.video_clips)} />
          <Row k={t("pl.files")} v={String(lock.counts.footage_files)} />
          <Row k={t("pl.needs")} v={String(lock.counts.files_needing_analysis)} warn={lock.counts.files_needing_analysis > 0} />
          <Row k={t("pl.unverified")} v={String(lock.counts.files_unverified)} warn={lock.counts.files_unverified > 0} />
          <Row k={t("pl.fingerprint")} v={lock.fingerprint.slice(0, 16)} title={lock.fingerprint} />
        </div>
      )}

      {lock && st?.verification && (
        <div className="mt-2">
          {st.verification.verified ? (
            <div className="flex items-center gap-2 text-ok"><CircleCheck size={14} /> {t("pl.verified", { at: fmtTime(st.last_check?.at) })}</div>
          ) : st.verification.last_result === "UNVERIFIABLE" ? (
            <div className="flex items-start gap-2 text-warn"><TriangleAlert size={14} className="mt-0.5 shrink-0" /><span>{t("pl.unverifiableNow", { reason: st.verification.unverifiable_reasons?.[0]?.message ?? "" })}</span></div>
          ) : null}
        </div>
      )}
      {lock && !st?.verification && <div className="mt-2 flex items-center gap-2 text-mute"><TriangleAlert size={14} /> {t("pl.notVerified")}</div>}

      {state === "Timeline Changed" && diff && (
        <div className="mt-2 rounded-lg bg-bg p-2">
          <div className="font-semibold text-warn">{t("pl.changedTitle")}</div>
          <div className="text-mute">{t("pl.diffCounts", { counts: Object.entries(diff.counts ?? {}).map(([k, v]) => `${k} ${v}`).join(", ") || "-" })}</div>
          {(diff.unresolved_by_matcher ?? 0) > 0 && <div className="text-warn">{t("pl.diffUnresolved", { n: diff.unresolved_by_matcher })}</div>}
        </div>
      )}

      {lock && <p className="mb-0 mt-2 text-mute">{t("pl.analysisNote")}</p>}
      {st && (
        <details className="mt-2 text-mute">
          <summary className="cursor-pointer">{t("pl.limits")}</summary>
          {lock && (
            <>
              <div className="mt-1 font-semibold">{t("pl.covers")}</div>
              <ul className="m-0 list-disc pl-5">{lock.covers.map((c) => <li key={c}>{c}</li>)}</ul>
              <div className="mt-1 font-semibold">{t("pl.notCovers")}</div>
              <ul className="m-0 list-disc pl-5">{lock.does_not_cover.map((c) => <li key={c}>{c}</li>)}</ul>
            </>
          )}
          <ul className="m-0 mt-1 list-disc pl-5">{st.limits.map((l) => <li key={l}>{l}</li>)}</ul>
        </details>
      )}
    </section>
  );
}

function Row({ k, v, title, warn }: { k: string; v: string; title?: string; warn?: boolean }) {
  return (
    <div className="flex gap-2" title={title}>
      <span className="text-mute">{k}:</span>
      <span className={`min-w-0 break-words font-medium ${warn ? "text-warn" : ""}`}>{v}</span>
    </div>
  );
}

function translateErr(e: PictureLockError, t: ReturnType<typeof useT>): string {
  const key = `pl.err.${e.code}` as TKey;
  const text = t(key);
  // Unknown code: the key comes back unchanged, so show the server's own specific message instead of a generic one.
  const specific = text === key ? e.message : text;
  return specific === e.message ? e.message : `${specific} ${e.message}`.trim();
}
