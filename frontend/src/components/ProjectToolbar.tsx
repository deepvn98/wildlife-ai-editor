import { CircleAlert, CircleCheck, Clapperboard, Loader2, Save } from "lucide-react";
import { useApp, type SaveResult } from "../stores/appStore";
import { useT, type TKey } from "../i18n";

type T = ReturnType<typeof useT>;
const NEED: Record<string, TKey> = { voice_over: "need.voice_over", footage: "need.footage" };

function describe(t: T, n: number, name: string, problems: string[]) {
  return `${t("seg.part", { n })} «${name}» (${problems.map((p) => t(NEED[p] ?? "need.voice_over")).join(", ")})`;
}

/** Toolbar shown at the top of every project page. More buttons can be added to the row later. */
export default function ProjectToolbar() {
  const { current, media, saving, saveProject, startBuild, saveResult } = useApp();
  const t = useT();
  if (!current) return null;

  // Save needs at least one part, and every part needs its footage folder AND voice-over on disk.
  const segments = media?.segments ?? [];
  const incomplete = segments
    .map((s, i) => ({
      n: i + 1,
      name: s.name,
      problems: [!s.footage_folder.exists && "footage", !s.voice_over?.exists && "voice_over"].filter(Boolean) as string[],
    }))
    .filter((s) => s.problems.length > 0);
  const hint = !media
    ? null
    : segments.length === 0
      ? t("toolbar.needsParts")
      : incomplete.length
        ? t("toolbar.needsComplete", { list: incomplete.map((s) => describe(t, s.n, s.name, s.problems)).join("; ") })
        : null;

  return (
    <div className="mb-4 flex flex-col gap-2 rounded-xl border border-line bg-panel px-3 py-2">
      <div className="flex items-center gap-3">
        <button className="btn btn-primary shrink-0" disabled={saving || !media || hint !== null} onClick={() => void saveProject()}>
          {saving ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />}
          {saving ? t("toolbar.saving") : t("toolbar.save")}
        </button>
        <button className="btn shrink-0" disabled={saving || !media || hint !== null} onClick={() => void startBuild()}>
          <Clapperboard size={15} /> {t("toolbar.build")}
        </button>
        {hint && !saving && <span className="text-warn">{hint}</span>}
      </div>
      {saveResult && <SaveMessage result={saveResult} />}
    </div>
  );
}

function SaveMessage({ result }: { result: SaveResult }) {
  const t = useT();
  let text: string;
  if (result.ok) {
    text = t(`save.${result.code}` as TKey);
  } else if (result.code === "missing_media") {
    const d = result.details as { no_segments?: boolean; incomplete?: { index: number; name: string; problems: string[] }[] } | null | undefined;
    const list = d?.no_segments ? t("save.err.no_parts") : (d?.incomplete ?? []).map((s) => describe(t, s.index, s.name, s.problems)).join("; ");
    text = t("save.err.missing_media", { list });
  } else if (result.code === "premiere_other_project_open") {
    text = t("save.err.premiere_other_project_open", { name: String(result.details?.open_project ?? "?") });
  } else {
    const key = `save.err.${result.code}` as TKey;
    const translated = t(key);
    text = translated === key ? t("save.err.generic", { msg: result.message ?? result.code }) : translated;
  }
  return (
    <div role={result.ok ? "status" : "alert"} className={`flex items-start gap-2 ${result.ok ? "text-ok" : "text-err"}`}>
      {result.ok ? <CircleCheck size={15} className="mt-0.5 shrink-0" /> : <CircleAlert size={15} className="mt-0.5 shrink-0" />}
      <span>{text}</span>
    </div>
  );
}
