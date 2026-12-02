import type { ReactNode } from "react";
import { Layers, Library, Mic, Film } from "lucide-react";
import { useApp } from "../stores/appStore";
import { EmptyState, PageHeader, basename } from "../components/ui";
import SegmentsPanel from "../components/SegmentsPanel";
import SharedMediaCard from "../components/SharedMediaCard";
import { useT } from "../i18n";
import type { SharedKind } from "../types/api";

function NeedsProject({ icon, title }: { icon: ReactNode; title: string }) {
  const go = useApp((s) => s.go);
  const t = useT();
  return (
    <>
      <PageHeader title={title} />
      <EmptyState icon={icon} title={t("common.noProject")} text={t("common.noProjectText")} action={<button className="btn btn-primary" onClick={() => go("projects")}>{t("common.goProjects")}</button>} />
    </>
  );
}

/** Footage folders + their voice-overs (needs an open project). */
export function SegmentsPage() {
  const current = useApp((s) => s.current);
  const t = useT();
  if (!current) return <NeedsProject icon={<Layers size={28} />} title={t("nav.segments")} />;
  return (
    <>
      <SegmentsPanel />
      <p className="text-mute">{t("media.note")}</p>
    </>
  );
}

/** Music / SFX are shared by all projects, so these pages work without an open project. */
export function SharedPage({ kind }: { kind: SharedKind }) {
  const t = useT();
  return (
    <>
      <PageHeader title={t(`${kind}.title`)} subtitle={t(`${kind}.desc`)} />
      <SharedMediaCard kind={kind} defaultOpen />
      <p className="mt-4 text-mute">{t("media.note")}</p>
    </>
  );
}

export function LibraryPage() {
  const { current, media, shared } = useApp();
  const t = useT();
  if (!current) return <NeedsProject icon={<Library size={28} />} title={t("library.title")} />;
  const segments = media?.segments ?? [];
  return (
    <>
      <PageHeader title={t("library.title")} subtitle={t("library.desc")} />
      <div className="grid grid-cols-2 gap-3">
        <div className="card col-span-2 p-3">
          <div className="mb-1 font-semibold">{t("seg.title")} <span className="text-mute">({segments.length})</span></div>
          {segments.length === 0 ? <div className="text-mute">—</div> : segments.map((s, i) => (
            <div key={s.segment_id} className="flex items-center gap-2">
              <span className="w-[56px] shrink-0 text-accent">{t("seg.part", { n: i + 1 })}</span>
              <Film size={13} className={s.footage_folder.exists ? "text-mute" : "text-err"} />
              <span className={`break-all ${s.footage_folder.exists ? "text-mute" : "text-err"}`}>{s.footage_folder.path}</span>
              <Mic size={13} className={s.voice_over?.exists ? "text-mute" : "text-err"} />
              <span className={s.voice_over?.exists ? "text-mute" : "text-err"}>{s.voice_over ? basename(s.voice_over.path) : t("seg.noVoice")}</span>
            </div>
          ))}
        </div>
        {(["music", "sfx"] as const).map((k) => (
          <div key={k} className="card p-3">
            <div className="mb-1 font-semibold">{t(`${k}.title`)} <span className="text-mute">({shared?.[k].length ?? 0})</span></div>
            {(shared?.[k] ?? []).length === 0 ? <div className="text-mute">—</div> : shared![k].map((i) => (
              <div key={i.path} className={`break-all ${i.exists ? "text-mute" : "text-err"}`}>{i.path}</div>
            ))}
          </div>
        ))}
      </div>
      <p className="mt-4 text-mute">{t("media.note")}</p>
    </>
  );
}
