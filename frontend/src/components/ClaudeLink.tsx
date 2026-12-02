import { useCallback, useEffect, useState } from "react";
import { Bot, CircleAlert, CircleCheck, FolderSearch, KeyRound, Loader2, RefreshCw, Trash2 } from "lucide-react";
import { api } from "../services/api";
import { useApp } from "../stores/appStore";
import { useT, type TKey } from "../i18n";
import type { ClaudeInfo, ClaudeMode, ClaudeTestResult, ComponentStatus } from "../types/api";

function sourceKey(source: string): TKey {
  if (source === "path") return "claude.src.path";
  if (source === "install") return "claude.src.install";
  if (source.startsWith("ide:.vscode")) return "claude.src.vscode";
  if (source === "ide:.cursor") return "claude.src.cursor";
  if (source === "ide:.windsurf") return "claude.src.windsurf";
  return "claude.src.other";
}

/** Settings card: link the app to Claude Code on this computer, or to an Anthropic API key. */
export default function ClaudeLink() {
  const t = useT();
  const refreshStatus = useApp((s) => s.refreshStatus);
  const [info, setInfo] = useState<ClaudeInfo | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [test, setTest] = useState<ClaudeTestResult | null>(null);
  const [key, setKey] = useState("");

  const run = useCallback(async (label: string, call: () => Promise<ClaudeInfo>) => {
    setBusy(label);
    setError(null);
    try {
      setInfo(await call());
      void refreshStatus(); // keep the top-bar Claude indicator in sync
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }, [refreshStatus]);

  useEffect(() => { void run("load", api.claude); }, [run]);

  const codeText = (code: string | null | undefined, detail: string | null | undefined): string => {
    const k = `claude.code.${code ?? ""}` as TKey;
    const text = t(k, { detail: detail ?? "" });
    return text === k ? detail ?? code ?? "" : text;
  };

  const mode = info?.mode ?? "none";
  const setMode = (m: ClaudeMode) => { setTest(null); void run("mode", () => api.claudeUpdate(m, info?.cli_path ?? null)); };
  const pick = (path: string | null) => { setTest(null); void run("mode", () => api.claudeUpdate("cli", path)); };

  async function browse() {
    const file = await window.electronAPI?.selectFile({
      title: t("claude.cli.dialog"),
      filters: [{ name: t("claude.cli.filter"), extensions: ["exe", "cmd"] }],
    });
    if (file) pick(file);
  }

  async function runTest() {
    setBusy("test");
    setTest(null);
    setError(null);
    try {
      setTest(await api.claudeTest());
      void refreshStatus();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  async function saveKey() {
    const k = key.trim();
    if (!k) return;
    await run("key", () => api.claudeSaveKey(k));
    setKey("");
    setTest(null);
  }

  const manual = info?.cli_path && !info.candidates.some((c) => c.path === info.cli_path) ? info.cli_path : null;
  const status: ComponentStatus | undefined = info?.status;
  const dot = status?.state === "online" ? "bg-ok" : status?.state === "error" ? "bg-err" : "bg-warn";

  return (
    <div className="card mt-4 flex max-w-2xl flex-col gap-3 p-4">
      <div>
        <div className="flex items-center gap-2 text-[14px] font-semibold"><Bot size={16} className="text-accent" /> {t("claude.title")}</div>
        <p className="m-0 mt-1 text-mute">{t("claude.desc")}</p>
      </div>

      {!info && busy === "load" && <div className="flex items-center gap-2 text-mute"><Loader2 size={14} className="animate-spin" /> {t("claude.cli.scanning")}</div>}

      {info && (
        <>
          <div role="radiogroup" className="flex flex-col gap-2">
            {(["none", "cli", "api"] as const).map((m) => (
              <label key={m} className="flex cursor-pointer items-center gap-2">
                <input type="radio" name="claude-mode" checked={mode === m} disabled={busy !== null} onChange={() => setMode(m)} />
                {t(`claude.mode.${m}`)}
              </label>
            ))}
          </div>

          {mode !== "none" && (
            <div className="rounded-lg border border-line bg-bg p-3">
              <div className="flex flex-wrap items-center gap-4">
                <label className="flex items-center gap-2">
                  <span className="text-mute">{t("claude.model")}</span>
                  <select className="input w-auto" value={info.model} disabled={busy !== null}
                    onChange={(e) => { setTest(null); void run("mode", () => api.claudeUpdate(info.mode, info.cli_path, e.target.value, info.effort)); }}>
                    {[["claude-sonnet-5-5", "Sonnet 5.5"], ["claude-opus-5-5", "Opus 5.5"], ["claude-haiku-5-5", "Haiku 5.5"], ["claude-fable-5-2", "Fable 5.2"]].map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                    {![ "claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2"].includes(info.model) && <option value={info.model}>{info.model}</option>}
                  </select>
                </label>
                <label className="flex items-center gap-2">
                  <span className="text-mute">{t("claude.effort")}</span>
                  <select className="input w-auto" value={info.effort} disabled={busy !== null}
                    onChange={(e) => { setTest(null); void run("mode", () => api.claudeUpdate(info.mode, info.cli_path, info.model, e.target.value)); }}>
                    {["low", "medium", "high", "xhigh", "max"].map((x) => <option key={x} value={x}>{x}</option>)}
                  </select>
                </label>
              </div>
              <p className="mb-0 mt-2 text-mute">{t("claude.modelNote")}</p>
            </div>
          )}

          {mode === "cli" && (
            <div className="rounded-lg border border-line bg-bg p-3">
              <div className="flex flex-col gap-2">
                <label className="flex cursor-pointer items-center gap-2">
                  <input type="radio" name="claude-cli" checked={!info.cli_path} disabled={busy !== null} onChange={() => pick(null)} />
                  {t("claude.cli.auto")}
                </label>
                {info.candidates.map((c) => (
                  <label key={c.path} className="flex cursor-pointer items-start gap-2">
                    <input type="radio" name="claude-cli" className="mt-1" checked={info.cli_path === c.path} disabled={busy !== null} onChange={() => pick(c.path)} />
                    <span className="min-w-0">
                      <span className="font-semibold">Claude Code {c.version}</span> <span className="text-mute">({t(sourceKey(c.source))})</span>
                      <span className="block break-all text-mute">{c.path}</span>
                    </span>
                  </label>
                ))}
                {manual && (
                  <label className="flex items-start gap-2">
                    <input type="radio" name="claude-cli" className="mt-1" checked readOnly />
                    <span className="min-w-0"><span className="font-semibold">{t("claude.cli.manual")}</span><span className="block break-all text-mute">{manual}</span></span>
                  </label>
                )}
              </div>
              {info.candidates.length === 0 && !manual && <p className="mb-0 mt-2 text-warn">{t("claude.cli.none")}</p>}
              <div className="mt-3 flex gap-2">
                <button className="btn" disabled={busy !== null} onClick={() => void run("scan", api.claudeDetect)}>
                  {busy === "scan" ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} {t("claude.cli.rescan")}
                </button>
                <button className="btn" disabled={busy !== null || !window.electronAPI} onClick={() => void browse()}><FolderSearch size={14} /> {t("claude.cli.browse")}</button>
              </div>
            </div>
          )}

          {mode === "api" && (
            <div className="rounded-lg border border-line bg-bg p-3">
              {info.has_api_key && (
                <div className="mb-2 flex items-center gap-2 text-ok"><KeyRound size={14} /> {t("claude.api.saved")}
                  <button className="btn btn-danger ml-auto" disabled={busy !== null} onClick={() => { setTest(null); void run("key", api.claudeDeleteKey); }}><Trash2 size={14} /> {t("claude.api.delete")}</button>
                </div>
              )}
              <div className="flex gap-2">
                <input
                  className="input" type="password" autoComplete="off" spellCheck={false}
                  value={key} placeholder={t("claude.api.placeholder")} onChange={(e) => setKey(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && void saveKey()}
                />
                <button className="btn btn-primary whitespace-nowrap" disabled={busy !== null || !key.trim()} onClick={() => void saveKey()}>{t("claude.api.save")}</button>
              </div>
              <p className="mb-0 mt-2 text-mute">{t("claude.api.note")}</p>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <span className="flex items-center gap-2" aria-live="polite">
              <span className={`h-2 w-2 shrink-0 rounded-full ${dot}`} />
              <span className="text-mute">{t("claude.status")}:</span> {status ? codeText(status.code, status.detail) : ""}
            </span>
            {mode !== "none" && (
              <button className="btn ml-auto" disabled={busy !== null} onClick={() => void runTest()} title={t(mode === "cli" ? "claude.testNote.cli" : "claude.testNote.api")}>
                {busy === "test" ? <Loader2 size={14} className="animate-spin" /> : <CircleCheck size={14} />} {busy === "test" ? t("claude.testing") : t("claude.test")}
              </button>
            )}
          </div>

          {test && (
            <div role="status" className={`flex items-start gap-2 ${test.ok ? "text-ok" : "text-err"}`}>
              {test.ok ? <CircleCheck size={15} className="mt-0.5 shrink-0" /> : <CircleAlert size={15} className="mt-0.5 shrink-0" />}
              <span>{test.ok ? t("claude.testOk", { ms: test.elapsed_ms }) : codeText(test.code, test.detail)}</span>
            </div>
          )}
        </>
      )}

      {error && <div role="alert" className="flex items-start gap-2 text-err"><CircleAlert size={15} className="mt-0.5 shrink-0" /> <span>{error}</span></div>}
    </div>
  );
}
