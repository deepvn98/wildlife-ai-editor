import { useCallback, useEffect, useState } from "react";
import { Plug, RefreshCw } from "lucide-react";
import { api } from "../services/api";
import { useApp } from "../stores/appStore";
import { EmptyState, PageHeader, StatusPill } from "../components/ui";
import { useT } from "../i18n";
import type { PremiereProject } from "../types/api";

export default function PremiereConnection() {
  const status = useApp((s) => s.status);
  const t = useT();
  const online = status?.premiere.state === "online";
  const [info, setInfo] = useState<PremiereProject | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setInfo(await api.premiereProject());
      setErr(null);
    } catch (e) {
      setInfo(null);
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  // Query Premiere live whenever the connection comes up.
  useEffect(() => {
    if (online) void load();
    else { setInfo(null); setErr(null); }
  }, [online, load]);

  return (
    <>
      <PageHeader
        title={t("prem.title")}
        subtitle={status?.premiere.detail ?? undefined}
        actions={
          <div className="flex items-center gap-2">
            <StatusPill label={t("top.premiere")} state={status?.premiere.state} />
            <button className="btn" disabled={!online || loading} onClick={() => void load()}><RefreshCw size={14} /> {t("prem.refresh")}</button>
          </div>
        }
      />
      {!online ? (
        <EmptyState icon={<Plug size={28} />} title={t("prem.waiting")} text={t("prem.waitingText")} />
      ) : (
        <div className="card flex max-w-2xl flex-col gap-3 p-4">
          {err && <div className="text-err">{err}</div>}
          {info ? (
            <>
              <div><div className="text-mute">{t("prem.project")}</div><div className="font-semibold">{info.name}</div><div className="break-all text-mute">{info.path}</div></div>
              <div><div className="text-mute">{t("prem.active")}</div><div className="font-semibold">{info.activeSequence ?? t("prem.none")}</div></div>
              <div>
                <div className="text-mute">{t("prem.sequences", { n: info.sequences.length })}</div>
                {info.sequences.map((s) => <div key={s.id}>{s.name}</div>)}
              </div>
              <div className="text-mute">{t("prem.root", { n: info.rootItems })}</div>
            </>
          ) : (
            !err && <div className="text-mute">{t("prem.reading")}</div>
          )}
        </div>
      )}
    </>
  );
}
