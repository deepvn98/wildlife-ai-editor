import { Bot } from "lucide-react";
import { EmptyState, PageHeader } from "../components/ui";
import { useT } from "../i18n";

export function AiWorkspace() {
  const t = useT();
  return (
    <>
      <PageHeader title={t("aiw.title")} subtitle={t("aiw.sub")} />
      <div className="grid grid-cols-2 gap-3">
        {(["aiw.history", "aiw.queue", "aiw.plan", "aiw.actions"] as const).map((k) => (
          <EmptyState key={k} icon={<Bot size={22} />} title={t(k)} text={t("aiw.nothing")} />
        ))}
      </div>
    </>
  );
}
