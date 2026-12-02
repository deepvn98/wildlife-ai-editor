import { useEffect, useState } from "react";
import { FileAudio, FolderOpen, X } from "lucide-react";
import { api } from "../services/api";
import { useApp } from "../stores/appStore";
import { useT } from "../i18n";
import { basename } from "./ui";

type Slot = "own" | "stock";

/** Add part: choose an Own folder, a Stock folder or both (at least one), and the voice-over. Own = footage already cut and chosen; Stock = the supporting library. */
export default function AddPartDialog({ onClose }: { onClose: () => void }) {
  const { current, addPart } = useApp();
  const t = useT();
  const pid = current?.project.project_id;
  const [own, setOwn] = useState<string | null>(null);
  const [stock, setStock] = useState<string | null>(null);
  const [voice, setVoice] = useState<string | null>(null);
  const [suggested, setSuggested] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  async function pickFolder(slot: Slot) {
    const picker = window.electronAPI;
    if (!picker || !pid) return;
    let start: string | undefined;
    try { start = (await api.dialogDir("footage", pid)).path ?? undefined; } catch { /* no remembered folder */ }
    const folders = await picker.selectFolders({ title: t(slot === "own" ? "src.pickOwn" : "src.pickStock"), defaultPath: start, multi: false });
    if (!folders || folders.length === 0) return;
    const folder = folders[0];
    (slot === "own" ? setOwn : setStock)(folder);
    if (!voice) {                                             // the voice file next to the footage folder is suggested, never chosen for the person
      try { setSuggested((await api.suggestVoice(pid, folder)).path); } catch { /* no suggestion */ }
    }
  }

  async function pickVoice() {
    const picker = window.electronAPI;
    if (!picker || !pid) return;
    let start = suggested ?? voice ?? undefined;
    if (!start) { try { start = (await api.dialogDir("voice", pid)).path ?? undefined; } catch { /* none */ } }
    const f = await picker.selectFile({ title: t("seg.pickVoiceFor", { name: basename(own ?? stock ?? "") }), defaultPath: start, filters: [{ name: t("seg.audioFilter"), extensions: ["mp3", "wav"] }] });
    if (f) setVoice(f);
  }

  const same = !!own && !!stock && own.toLowerCase() === stock.toLowerCase();
  const ready = (!!own || !!stock) && !same && !busy;

  async function submit() {
    if (!ready) return;
    setBusy(true);
    const ok = await addPart({ own, stock, voice });
    setBusy(false);
    if (ok) onClose();
  }

  const card = (slot: Slot, path: string | null, set: (v: string | null) => void) => (
    <div className={`rounded-lg border p-3 ${slot === "own" ? "border-l-4 border-line" : "border-l-4 border-line"}`}>
      <div className="font-semibold">{t(slot === "own" ? "src.ownCard" : "src.stockCard")}</div>
      {path ? (
        <div className="mt-1 flex items-start gap-2">
          <span className="min-w-0 flex-1 break-all text-fg">{path}</span>
          <button className="btn" aria-label={t("part.clear")} onClick={() => set(null)}><X size={13} /></button>
        </div>
      ) : <div className="mt-1 text-mute">{t("part.noFolder")}</div>}
      <button className="btn mt-2" onClick={() => void pickFolder(slot)}><FolderOpen size={14} /> {t(slot === "own" ? "src.pickOwnBtn" : "src.pickStockBtn")}</button>
    </div>
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true" aria-label={t("part.title")}>
      <div className="card flex max-h-full w-full max-w-xl flex-col gap-3 overflow-auto p-4">
        <div>
          <h2 className="m-0 text-[15px] font-semibold">{t("part.title")}</h2>
          <p className="m-0 mt-1 text-mute">{t("part.desc")}</p>
        </div>
        {card("own", own, setOwn)}
        {card("stock", stock, setStock)}
        <div className="rounded-lg border border-line p-3">
          <div className="font-semibold">{t("part.voice")}</div>
          <div className={`mt-1 break-all ${voice ? "text-fg" : "text-mute"}`}>{voice ?? (suggested ? t("part.voiceSuggested", { name: basename(suggested) }) : t("part.noVoice"))}</div>
          <button className="btn mt-2" onClick={() => void pickVoice()}><FileAudio size={14} /> {t("part.pickVoice")}</button>
        </div>
        {same && <div role="alert" className="text-err">{t("part.same")}</div>}
        {!own && !stock && <div className="text-mute">{t("part.needOne")}</div>}
        <div className="flex justify-end gap-2">
          <button className="btn" disabled={busy} onClick={onClose}>{t("part.cancel")}</button>
          <button className="btn btn-primary" disabled={!ready} onClick={() => void submit()}>{t("part.create")}</button>
        </div>
      </div>
    </div>
  );
}
