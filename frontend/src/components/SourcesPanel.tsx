import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Folder, FolderOpen, Sparkles, TriangleAlert, X } from "lucide-react";
import { api } from "../services/api";
import { useApp } from "../stores/appStore";
import { useT } from "../i18n";
import type { FootageKind, SourceStatus, OwnOrder, SegmentLibrary, SegmentStatus, SentenceList } from "../types/api";

/** Footage sources (Own / Stock) and the climax guide of one part. Milestone 2 projects only. */
export default function SegmentDetails({ segment: s }: { segment: SegmentStatus }) {
  const { current, saveClimax, confirmClimax, confirmOwnOrder } = useApp();
  const t = useT();
  const pid = current?.project.project_id;
  const [open, setOpen] = useState(!s.climax_provided);
  const [lib, setLib] = useState<SegmentLibrary | null>(null);
  const [sentences, setSentences] = useState<SentenceList | null>(null);
  const [order, setOrder] = useState<OwnOrder | null>(null);
  const [desc, setDesc] = useState(s.climax.description);
  const [fromText, setFromText] = useState(s.climax.from_text);
  const [toText, setToText] = useState(s.climax.to_text);
  const sourcesKey = s.sources.map((x) => `${x.source_id}:${x.kind}:${x.overrides.length}:${x.path.path}`).join("|");

  const refresh = useCallback(async () => {
    if (!pid) return;
    try {
      setLib(await api.segmentLibrary(pid, s.segment_id));
    } catch {
      setLib(null);
    }
    try {
      setSentences(await api.segmentSentences(pid, s.segment_id));
    } catch {
      setSentences(null);
    }
    try {
      setOrder(await api.ownOrder(pid, s.segment_id));
    } catch {
      setOrder(null);
    }
  }, [pid, s.segment_id]);

  useEffect(() => {
    if (open) void refresh();
  }, [open, sourcesKey, refresh]);
  useEffect(() => {
    setDesc(s.climax.description);
    setFromText(s.climax.from_text);
    setToText(s.climax.to_text);
  }, [s.climax.description, s.climax.from_text, s.climax.to_text]);

  const ft = fromText.trim();
  const tt = toText.trim();
  const hasTexts = ft !== "" && tt !== "";
  // a range saved by an older version (sentence numbers) is kept when no sentences are typed
  const keepA = !ft && !tt && s.climax.range_source === "user" ? s.climax.from_sentence : null;
  const keepB = !ft && !tt && s.climax.range_source === "user" ? s.climax.to_sentence : null;
  const dirty = desc.trim() !== s.climax.description || ft !== s.climax.from_text || tt !== s.climax.to_text;
  const rangeProblem = (ft === "") !== (tt === "") ? t("src.textsBoth") : null;
  const resolved = sentences?.resolved ?? null;
  const noGuide = desc.trim() === "" && !hasTexts && keepA === null;
  const own = lib?.own_files ?? 0;
  const stock = lib?.stock_files ?? 0;
  const summary = [
    t("src.sumFiles", { own, stock }),
    s.climax.no_climax ? t("src.sumNoClimax") : s.climax.from_text && s.climax.to_text
      ? (resolved ? t("src.sumRange", { a: resolved.from_sentence, b: resolved.to_sentence }) : t("src.sumTexts"))
      : s.climax.from_sentence !== null && s.climax.to_sentence !== null
        ? t("src.sumRange", { a: s.climax.from_sentence, b: s.climax.to_sentence })
        : s.climax.description ? t("src.sumDescOnly") : t("src.sumNone"),
  ].join(" · ");

  return (
    <div className="mt-2 border-t border-line pt-2">
      <button className="flex w-full items-center gap-2 border-0 bg-transparent p-0 text-left text-[12px] font-semibold text-fg" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {t("src.title")}
        <span className={`font-normal ${s.climax_provided ? "text-mute" : "text-warn"}`}>{s.climax_provided ? summary : t("src.needGuide")}</span>
      </button>
      {open && (
        <div className="mt-2 flex flex-col gap-3 pl-5">
          <FolderCards s={s} lib={lib} />

          {order && order.files.length > 0 && (
            <div>
              <span className="text-[11px] font-semibold uppercase tracking-wide text-mute">{t("src.ownOrder", { n: order.files.length })}</span>
              <p className="m-0 mb-1 text-mute">{t("src.ownOrderHelp")}</p>
              <ol className="m-0 flex list-none flex-wrap gap-1 p-0">
                {order.files.map((f) => <li key={f.file_key} className="rounded-md border border-line px-2 py-0.5" title={f.path}>{f.order}. {f.name}</li>)}
              </ol>
              {!order.clear && !order.confirmed && (
                <div className="mt-1 flex items-center gap-2 text-warn">
                  <TriangleAlert size={13} /> {t("src.orderUnclear")}
                  <button className="btn" onClick={() => void confirmOwnOrder(s.segment_id)}>{t("src.orderConfirm")}</button>
                </div>
              )}
              {!order.clear && order.confirmed && <p className="m-0 mt-1 text-mute">{t("src.orderConfirmed")}</p>}
            </div>
          )}

          <div>
            <span className="text-[11px] font-semibold uppercase tracking-wide text-mute">{t("src.climax")}</span>
            <p className="m-0 mb-1 text-mute">{t("src.climaxHelp")}</p>
            {s.climax.no_climax ? (
              <div className="flex items-center gap-2 rounded-md border border-line p-2">
                <span className="text-ok">{t("src.noClimaxOn")}</span>
                <button className="btn" onClick={() => void saveClimax(s.segment_id, "", null, null, "", "", false)}>{t("src.noClimaxUndo")}</button>
              </div>
            ) : (<>
            <label className="block text-[11px] text-mute" htmlFor={`desc-${s.segment_id}`}>{t("src.description")}</label>
            <textarea id={`desc-${s.segment_id}`} className="input min-h-[64px] w-full" maxLength={4000} value={desc} placeholder={t("src.descPlaceholder")} onChange={(e) => setDesc(e.target.value)} />
            <label className="mt-2 block text-[11px] text-mute" htmlFor={`from-${s.segment_id}`}>{t("src.fromText")}</label>
            <textarea id={`from-${s.segment_id}`} className="input min-h-[44px] w-full" maxLength={2000} value={fromText} placeholder={t("src.fromTextPlaceholder")} onChange={(e) => setFromText(e.target.value)} />
            <label className="mt-2 block text-[11px] text-mute" htmlFor={`to-${s.segment_id}`}>{t("src.toText")}</label>
            <textarea id={`to-${s.segment_id}`} className="input min-h-[44px] w-full" maxLength={2000} value={toText} placeholder={t("src.toTextPlaceholder")} onChange={(e) => setToText(e.target.value)} />
            {rangeProblem && <p className="m-0 mt-1 text-err">{rangeProblem}</p>}
            {s.climax.from_text && s.climax.to_text && !dirty && (
              resolved
                ? <p className="m-0 mt-1 text-ok">{t("src.matched", { a: resolved.from_sentence, b: resolved.to_sentence, s: Math.round(resolved.to_seconds - resolved.from_seconds) })}</p>
                : sentences?.error
                  ? <p className="m-0 mt-1 text-err"><TriangleAlert size={12} className="inline" /> {sentences.error.message}</p>
                  : <p className="m-0 mt-1 text-mute">{t("src.matchLater")}</p>
            )}
            {!s.climax.from_text && s.climax.from_sentence !== null && s.climax.range_source === "user" && <p className="m-0 mt-1 text-mute">{t("src.sumRange", { a: s.climax.from_sentence ?? 0, b: s.climax.to_sentence ?? 0 })}</p>}
            {s.climax.description && !hasTexts && s.climax.from_sentence === null && <p className="m-0 mt-1 text-mute"><Sparkles size={12} className="inline" /> {t("src.rangeLater")}</p>}
            {s.climax.range_source === "claude" && s.climax.from_sentence !== null && (
              <div className={`mt-2 rounded-md border p-2 ${s.climax.range_confirmed ? "border-line" : "border-warn"}`}>
                <div className="flex items-center gap-2">
                  <Sparkles size={13} /> {t("src.proposed", { a: s.climax.from_sentence ?? 0, b: s.climax.to_sentence ?? 0 })}
                  {s.climax.range_confirmed ? <span className="text-ok">{t("src.confirmed")}</span> : <button className="btn btn-primary" onClick={() => void confirmClimax(s.segment_id)}>{t("src.confirm")}</button>}
                </div>
                {s.climax.proposal_note && <p className="m-0 mt-1 text-mute">{s.climax.proposal_note}</p>}
                {!s.climax.range_confirmed && <p className="m-0 mt-1 text-mute">{t("src.confirmHelp")}</p>}
              </div>
            )}
            <div className="mt-2 flex items-center gap-2">
              <button className="btn btn-primary" disabled={!dirty || !!rangeProblem || noGuide} onClick={() => void saveClimax(s.segment_id, desc, keepA, keepB, fromText, toText)}>{t("src.save")}</button>
              {noGuide && <span className="text-warn">{t("src.needGuide")}</span>}
              <button className="btn ml-auto" onClick={() => void saveClimax(s.segment_id, "", null, null, "", "", true)}>{t("src.noClimaxBtn")}</button>
            </div>
            </>)}
          </div>
        </div>
      )}
    </div>
  );
}

/** Two cards: Own and Stock. Sources saved by an older version (more than one per kind, sub-folder labels) are kept and listed under the card. */
function FolderCards({ s, lib }: { s: SegmentStatus; lib: SegmentLibrary | null }) {
  const t = useT();
  const { pickSource } = useApp();
  const total = lib?.sources.reduce((n, x) => n + x.video_files, 0) ?? 0;
  return (
    <div className="flex flex-col gap-2">
      <span className="text-[11px] font-semibold uppercase tracking-wide text-mute">{t("src.folders")}</span>
      <div className="grid gap-2 [grid-template-columns:repeat(auto-fit,minmax(320px,1fr))]">
        {(["own", "stock"] as FootageKind[]).map((kind) => {
          const mine = s.sources.filter((x) => x.kind === kind);
          const first = mine[0];
          const ls = first ? lib?.sources.find((y) => y.source_id === first.source_id) : undefined;
          const exists = first ? first.path.exists : false;
          const count = mine.reduce((n, x) => n + (lib?.sources.find((y) => y.source_id === x.source_id)?.video_files ?? 0), 0);
          return (
            <div key={kind} className={`min-w-0 rounded-md border border-line border-l-4 p-3 ${kind === "own" ? "border-l-accent" : "border-l-ok"}`}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2 font-semibold">
                  {first ? <FolderOpen size={18} className="shrink-0" /> : <Folder size={18} className="shrink-0" />}
                  <span className="truncate">{t(kind === "own" ? "src.ownCard" : "src.stockCard")}</span>
                </div>
                <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] ${first && exists ? "border-ok text-ok" : "border-line text-mute"}`}>{first ? (exists ? t("src.chosen") : t("seg.footageMissing")) : t("src.notChosen")}</span>
              </div>
              <div className="mt-1 text-mute">
                {first ? (ls || lib ? t("src.cardCount", { n: count }) : "…") : t(kind === "own" ? "src.noOwn" : "src.noStock")}
                {kind === "own" && first ? ` · ${t("src.fixedOrder")}` : ""}
              </div>
              {first && <div className={`mt-1 break-all ${exists ? "" : "text-err"}`} title={first.path.path}>{first.path.path}</div>}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <button className={`btn ${kind === "stock" && !first ? "btn-primary" : ""}`} onClick={() => void pickSource(s.segment_id, kind, first?.source_id)}>
                  {t(first ? (kind === "own" ? "src.changeOwn" : "src.changeStock") : kind === "own" ? "src.pickOwnBtn" : "src.pickStockBtn")}
                </button>
              </div>
              {first && <SubFolders s={s} src={first} lib={lib} />}
              {mine.length > 1 && (
                <div className="mt-2 border-t border-line pt-2">
                  <div className="text-[11px] uppercase tracking-wide text-mute">{t("src.extra")}</div>
                  {mine.slice(1).map((x) => <ExtraSource key={x.source_id} s={s} src={x} lib={lib} />)}
                </div>
              )}
            </div>
          );
        })}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 rounded-md border border-line px-3 py-2 text-mute">
        <span>{t("src.total", { n: total })}</span>
        <span>Own: {lib?.own_files ?? 0}</span>
        <span>Stock: {lib?.stock_files ?? 0}</span>
      </div>
      {lib && lib.name_collisions.length > 0 && <p className="m-0 text-warn">{t("src.nameCollision", { n: lib.name_collisions.length })}</p>}
      {lib && lib.duplicate_files.length > 0 && <p className="m-0 text-warn">{t("src.duplicateFiles", { n: lib.duplicate_files.length })}</p>}
    </div>
  );
}

function ExtraSource({ s, src, lib }: { s: SegmentStatus; src: SourceStatus; lib: SegmentLibrary | null }) {
  const t = useT();
  const { setSourceKind, removeSource } = useApp();
  return (
    <div className="mt-1">
      <div className="flex min-w-0 items-center gap-2">
        <div className={`min-w-0 flex-1 break-all ${src.path.exists ? "" : "text-err"}`} title={src.path.path}>{src.path.path}</div>
        <select className="input !w-[150px] shrink-0" value={src.kind} aria-label={t("src.kind")} onChange={(e) => void setSourceKind(s.segment_id, src.source_id, e.target.value as FootageKind)}>
          <option value="own">{t("src.own")}</option>
          <option value="stock">{t("src.stock")}</option>
        </select>
        <button className="btn btn-danger shrink-0" disabled={s.sources.length === 1} aria-label={t("common.remove")} onClick={() => void removeSource(s.segment_id, src.source_id)}><X size={14} /></button>
      </div>
      <SubFolders s={s} src={src} lib={lib} />
    </div>
  );
}

/** Sub-folders may carry their own label (set in an older version or here); they are shown only on request. */
function SubFolders({ s, src, lib }: { s: SegmentStatus; src: SourceStatus; lib: SegmentLibrary | null }) {
  const t = useT();
  const { setOverride } = useApp();
  const [open, setOpen] = useState(false);
  const ls = lib?.sources.find((y) => y.source_id === src.source_id);
  if (!ls || ls.subfolders.length === 0) return null;
  return (
    <div className="mt-1">
      <button className="border-0 bg-transparent p-0 text-[11px] text-accent" onClick={() => setOpen(!open)}>{open ? t("src.hideSub") : t("src.showSub", { n: ls.subfolders.length })}</button>
      {open && (
        <div className="mt-1 flex flex-col gap-1">
          {ls.subfolders.map((f) => (
            <div key={f.path} className="flex min-w-0 items-center gap-2">
              <span className="min-w-0 flex-1 truncate" title={f.path}>{f.name}</span>
              <span className="shrink-0 text-mute">{t("src.videos", { n: f.video_files })}</span>
              <select
                className="input !w-[150px] shrink-0"
                value={f.inherited ? "inherit" : f.kind}
                aria-label={t("src.kind")}
                onChange={(e) => void setOverride(s.segment_id, src.source_id, f.path, e.target.value === "inherit" ? null : (e.target.value as FootageKind))}
              >
                <option value="inherit">{t("src.inherit", { kind: t(src.kind === "own" ? "src.own" : "src.stock") })}</option>
                <option value="own">{t("src.own")}</option>
                <option value="stock">{t("src.stock")}</option>
              </select>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
