import { useApp } from "../stores/appStore";
import { PageHeader } from "../components/ui";
import ClaudeLink from "../components/ClaudeLink";
import { useT } from "../i18n";

export default function Settings() {
  const { workspace, status, selectWorkspace, language, setLanguage } = useApp();
  const t = useT();

  async function change() {
    const picked = await window.electronAPI?.selectFolders({ title: t("setup.dialog") });
    if (picked?.[0]) await selectWorkspace(picked[0]);
  }

  return (
    <>
      <PageHeader title={t("set.title")} />
      <div className="card flex max-w-2xl flex-col gap-3 p-4">
        <div>
          <div className="text-mute">{t("set.workspace")}</div>
          <div className="break-all font-semibold">{workspace?.path}</div>
          {workspace?.onedrive_warning && <div className="text-warn">{t("set.onedrive")}</div>}
        </div>
        <div><button className="btn" onClick={change} disabled={!window.electronAPI}>{t("set.change")}</button></div>
        <div>
          <div className="mb-1 text-mute">{t("set.langLabel")}</div>
          <div className="flex gap-2">
            <button className={`btn ${language === "vi" ? "btn-primary" : ""}`} onClick={() => setLanguage("vi")}>Tiếng Việt</button>
            <button className={`btn ${language === "en" ? "btn-primary" : ""}`} onClick={() => setLanguage("en")}>English</button>
          </div>
        </div>
        <div className="text-mute">{t("set.backend", { v: status?.version ?? "—" })}</div>
      </div>
      <ClaudeLink />
    </>
  );
}
