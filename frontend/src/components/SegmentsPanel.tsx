import {
  DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors,
  type Announcements, type DragEndEvent,
} from "@dnd-kit/core";
import { SortableContext, arrayMove, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { restrictToParentElement, restrictToVerticalAxis } from "@dnd-kit/modifiers";
import { CSS } from "@dnd-kit/utilities";
import { FileAudio, Film, FolderPlus, GripVertical, Layers, Mic, TriangleAlert, X } from "lucide-react";
import { useState } from "react";
import { useApp } from "../stores/appStore";
import AddPartDialog from "./AddPartDialog";
import { useT } from "../i18n";
import type { SegmentStatus } from "../types/api";
import { EmptyState, basename } from "./ui";
import SegmentDetails from "./SourcesPanel";

type T = ReturnType<typeof useT>;

/** The parts of the video: each is a footage folder plus the voice-over that narrates it. Drag to reorder. */
export default function SegmentsPanel() {
  const { media, reorderSegments, switchToMilestone2 } = useApp();
  const [adding, setAdding] = useState(false);
  const t = useT();
  const segments = media?.segments ?? [];
  const ids = segments.map((s) => s.segment_id);

  const sensors = useSensors(
    // A small movement threshold keeps a plain click on the handle from starting a drag.
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  function onDragEnd({ active, over }: DragEndEvent) {
    if (!over || active.id === over.id) return; // dropped outside the list, or in place: nothing changes
    const from = ids.indexOf(String(active.id));
    const to = ids.indexOf(String(over.id));
    if (from < 0 || to < 0) return;
    void reorderSegments(arrayMove(ids, from, to));
  }

  const nameOf = (id: string | number) => segments.find((s) => s.segment_id === id)?.name ?? "";
  const posOf = (id: string | number) => ids.indexOf(String(id)) + 1;
  const announcements: Announcements = {
    onDragStart: ({ active }) => t("seg.dndPickup", { name: nameOf(active.id), n: posOf(active.id), total: ids.length }),
    onDragOver: ({ active, over }) => (over ? t("seg.dndOver", { name: nameOf(active.id), n: posOf(over.id), total: ids.length }) : undefined),
    onDragEnd: ({ active, over }) => t("seg.dndDrop", { name: nameOf(active.id), n: posOf(over?.id ?? active.id), total: ids.length }),
    onDragCancel: ({ active }) => t("seg.dndCancel", { name: nameOf(active.id) }),
  };

  return (
    <section className="mb-4">
      <div className="mb-2 flex items-start justify-between gap-4">
        <div>
          <h2 className="m-0 text-[14px] font-semibold">{t("seg.title")}</h2>
          <p className="m-0 mt-1 text-mute">{t("seg.desc")}</p>
        </div>
        <button className="btn btn-primary whitespace-nowrap" onClick={() => setAdding(true)}>
          <FolderPlus size={15} /> {t("seg.add")}
        </button>
      </div>

      {media?.mode === "legacy" && segments.length > 0 && (
        <div className="card mb-2 flex items-center justify-between gap-3 border-warn p-3">
          <div>
            <div className="font-semibold">{t("src.legacyTitle")}</div>
            <div className="text-mute">{t("src.legacyText")}</div>
          </div>
          <button className="btn whitespace-nowrap" onClick={() => { if (window.confirm(t("src.switchConfirm"))) void switchToMilestone2(); }}>{t("src.switch")}</button>
        </div>
      )}
      {media?.mode === "milestone2" && segments.some((s) => !s.climax_provided) && (
        <div className="card mb-2 flex items-center gap-2 border-warn p-3 text-warn"><TriangleAlert size={15} /> {t("src.missingGuide", { parts: segments.filter((s) => !s.climax_provided).map((s) => s.name).join(", ") })}</div>
      )}
      {segments.length === 0 ? (
        <EmptyState icon={<Layers size={26} />} title={t("seg.empty")} text={t("seg.emptyText")} />
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          modifiers={[restrictToVerticalAxis, restrictToParentElement]}
          onDragEnd={onDragEnd}
          accessibility={{ announcements, screenReaderInstructions: { draggable: t("seg.dndHelp") } }}
        >
          <SortableContext items={ids} strategy={verticalListSortingStrategy}>
            <div className="flex flex-col gap-2">
              {segments.map((s, i) => <SegmentRow key={s.segment_id} segment={s} index={i} t={t} milestone2={media?.mode === "milestone2"} />)}
            </div>
          </SortableContext>
        </DndContext>
      )}
      {adding && <AddPartDialog onClose={() => setAdding(false)} />}
    </section>
  );
}

function SegmentRow({ segment: s, index, t, milestone2 }: { segment: SegmentStatus; index: number; t: T; milestone2: boolean }) {
  const { pickVoice, removeSegment } = useApp();
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: s.segment_id });

  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={`card relative p-3 ${isDragging ? "z-10 border-accent opacity-90 shadow-2xl" : ""}`}
    >
      <div className="flex items-center gap-3">
      {/* Only the handle starts a drag, so selecting text or pressing the buttons never moves the row. */}
      <button
        ref={setActivatorNodeRef}
        {...attributes}
        {...listeners}
        aria-label={t("seg.drag")}
        title={t("seg.drag")}
        className={`flex shrink-0 touch-none items-center rounded-md border-0 bg-transparent p-1 text-mute hover:bg-card2 hover:text-fg ${isDragging ? "cursor-grabbing" : "cursor-grab"}`}
      >
        <GripVertical size={18} />
      </button>
      <div className="w-[56px] shrink-0 text-[11px] font-semibold uppercase tracking-wide text-accent">{t("seg.part", { n: index + 1 })}</div>
      <div className="min-w-0 flex-1">
        <div className="truncate font-semibold" title={s.name}>{s.name}</div>
        <div className={`flex items-center gap-2 break-all ${s.footage_folder.exists ? "text-mute" : "text-err"}`} title={s.footage_folder.path}>
          <Film size={13} className="shrink-0" /> {s.footage_folder.path}
          {!s.footage_folder.exists && <span className="flex items-center gap-1"><TriangleAlert size={13} /> {t("seg.footageMissing")}</span>}
        </div>
        <div className={`flex items-center gap-2 ${!s.voice_over ? "text-warn" : s.voice_over.exists ? "text-mute" : "text-err"}`} title={s.voice_over?.path}>
          <Mic size={13} className="shrink-0" />
          {!s.voice_over && t("seg.noVoice")}
          {s.voice_over && <span className="break-all">{basename(s.voice_over.path)}</span>}
          {s.voice_over && !s.voice_over.exists && <span className="flex items-center gap-1"><TriangleAlert size={13} /> {t("seg.voiceMissing")}</span>}
        </div>
      </div>
      <button className="btn whitespace-nowrap" onClick={() => void pickVoice(s.segment_id)}>
        <FileAudio size={14} /> {s.voice_over ? t("seg.changeVoice") : t("seg.chooseVoice")}
      </button>
      <button className="btn btn-danger" aria-label={`${t("common.remove")} ${s.name}`} title={t("common.remove")} onClick={() => void removeSegment(s.segment_id)}><X size={14} /></button>
      </div>
      {milestone2 && <SegmentDetails segment={s} />}
    </div>
  );
}
