import { useEffect, useState } from "react";

/** 75 -> "1:15", 3725 -> "1:02:05" (the same in every language). */
export function fmtDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

/** A timer that counts up every second from a start time (ISO string or epoch seconds). */
export function Elapsed({ since }: { since: string | number }) {
  const start = typeof since === "number" ? since * 1000 : Date.parse(since);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  return <>{Number.isFinite(start) ? fmtDuration((now - start) / 1000) : "…"}</>;
}
