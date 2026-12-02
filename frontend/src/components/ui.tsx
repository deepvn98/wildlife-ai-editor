import type { ReactNode } from "react";
import type { ComponentState } from "../types/api";
import { useT } from "../i18n";

const DOT: Record<ComponentState, string> = {
  online: "bg-ok",
  offline: "bg-err",
  not_configured: "bg-warn",
  error: "bg-err",
};

export function StatusPill({ label, state, detail }: { label: string; state: ComponentState | undefined; detail?: string | null }) {
  const t = useT();
  const s = state ?? "offline";
  return (
    <span title={detail ?? undefined} className="inline-flex items-center gap-2 rounded-full bg-card2 px-3 py-1 text-[12px] font-medium">
      <span className={`h-2 w-2 rounded-full ${DOT[s]}`} />
      {label}: {t(`state.${s}`)}
    </span>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex items-start justify-between gap-4">
      <div>
        <h1 className="m-0 text-[17px] font-semibold">{title}</h1>
        {subtitle && <p className="m-0 mt-1 text-mute">{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}

export function EmptyState({ icon, title, text, action }: { icon: ReactNode; title: string; text: string; action?: ReactNode }) {
  return (
    <div className="card flex flex-col items-center gap-2 px-6 py-10 text-center">
      <div className="text-accent">{icon}</div>
      <div className="text-[14px] font-semibold">{title}</div>
      <p className="m-0 max-w-md text-mute">{text}</p>
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export function basename(p: string) {
  return p.split(/[\\/]/).filter(Boolean).pop() ?? p;
}
