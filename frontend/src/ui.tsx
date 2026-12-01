import { useEffect, useRef, useState, type ReactNode } from "react";
import { chipFor, DASH } from "./format";
import type { ApiState } from "./api";

/** Status as a coloured triangle (green ok, yellow outline unverified, orange review, red error, grey other); the full status is
 *  the tooltip and the accessible name. Text is shown only when a caller passes a short `label`. */
export function StatusChip({ value, label }: { value: string | null | undefined; label?: string }) {
  const c = chipFor(value);
  const cls = `mark ${c.cls}${c.dashed ? " dashed" : ""}`;
  const tri = <svg viewBox="0 0 10 10" aria-hidden="true"><path d="M5 1.2 9.2 8.8H.8z" /></svg>;
  if (label) return <span className={cls} title={c.label}>{tri}<span>{label}</span></span>;
  return <span className={cls} title={c.label} role="img" aria-label={c.label}>{tri}</span>;
}

const SIGNAL: Record<string, [string, string]> = { positive: ["c-ok", "M5 1.5 9 8.5H1z"], negative: ["c-bad", "M5 8.5 9 1.5H1z"], mixed: ["c-warn", "M5 1 9 5 5 9 1 5z"] };
/** Direction of a rule finding: ▲ positive, ▼ negative, ◆ mixed, grey ◆ neutral. */
export function SignalMark({ signal }: { signal: string }) {
  const [cls, d] = SIGNAL[signal] ?? ["c-off", "M5 1 9 5 5 9 1 5z"];
  return <span className={`mark ${cls}`} title={signal} role="img" aria-label={signal}><svg viewBox="0 0 10 10" aria-hidden="true"><path d={d} /></svg></span>;
}

export function Skeleton({ w = "100%", h = 14 }: { w?: number | string; h?: number }) {
  return <div className="sk" style={{ width: w, height: h }} aria-hidden="true" />;
}

export function SkeletonRows({ rows = 6 }: { rows?: number }) {
  return (
    <div className="stack" style={{ gap: 12 }} role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} w={`${92 - (i % 3) * 14}%`} h={16} />
      ))}
    </div>
  );
}

/** Counts up once on mount; reduced-motion users get the final value immediately. */
export function CountUp({ to, format }: { to: number; format?: (n: number) => string }) {
  const [v, setV] = useState(0);
  useEffect(() => {
    if (document.documentElement.dataset.motion === "reduced") {
      setV(to);
      return;
    }
    let raf = 0;
    const t0 = performance.now();
    const step = (t: number) => {
      const p = Math.min(1, (t - t0) / 700);
      setV(to * (1 - Math.pow(1 - p, 3)));
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [to]);
  return <>{format ? format(v) : Math.round(v)}</>;
}

/** Tiny trend line. Points are plotted as given; no values are derived here. */
export function Sparkline({ values, width = 84, height = 26 }: { values: (number | null)[]; width?: number; height?: number }) {
  const pts = values.map((v, i) => ({ v, i })).filter((p): p is { v: number; i: number } => p.v !== null);
  if (pts.length < 2) return <span className="faint">{DASH}</span>;
  const min = Math.min(...pts.map((p) => p.v));
  const max = Math.max(...pts.map((p) => p.v));
  const span = max - min || 1;
  const x = (i: number) => 3 + (i / Math.max(values.length - 1, 1)) * (width - 6);
  const y = (v: number) => height - 3 - ((v - min) / span) * (height - 6);
  const d = pts.map((p, k) => `${k === 0 ? "M" : "L"}${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");
  const last = pts[pts.length - 1];
  return (
    <svg className="spark" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true" style={{ ["--len" as string]: 220 }}>
      <path d={d} fill="none" stroke="var(--ac)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx={x(last.i)} cy={y(last.v)} r="2.6" fill="var(--ac)" />
    </svg>
  );
}

export function Bar({ pct, color = "var(--ac)" }: { pct: number; color?: string }) {
  return (
    <div className="bar" role="presentation">
      <i style={{ width: `${Math.max(0, Math.min(100, pct))}%`, background: color }} />
    </div>
  );
}

export function Notes({ notes }: { notes?: string[] }) {
  if (!notes || notes.length === 0) return null;
  return (
    <div className="small faint" style={{ marginTop: 12, lineHeight: 1.6 }}>
      {notes.map((n, i) => (
        <div key={i}>ⓘ {n}</div>
      ))}
    </div>
  );
}

/** Shows a skeleton while loading, the error when the request failed, and the children once data is there. */
export function Async<T>({ state, rows, children }: { state: ApiState<T>; rows?: number; children: (data: T, env: NonNullable<ApiState<T>["env"]>) => ReactNode }) {
  if (state.loading) return <SkeletonRows rows={rows} />;
  if (state.error) {
    // A 404 / 422 message from the API is the whole story; only a network or server failure means the service is not reachable.
    const unreachable = /failed to fetch|networkerror|^HTTP 5\d\d/i.test(state.error);
    return <div className="callout err">Could not load data: {state.error}.{unreachable ? " The data service is not reachable right now; try again in a minute." : ""}</div>;
  }
  if (!state.env) return null;
  return <>{children(state.env.data, state.env)}</>;
}

export function useDebounced<T>(value: T, ms = 200): T {
  const [v, setV] = useState(value);
  const t = useRef<number | undefined>(undefined);
  useEffect(() => {
    window.clearTimeout(t.current);
    t.current = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t.current);
  }, [value, ms]);
  return v;
}

const I = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);
export const Icons = {
  settings: I("M12 15a3 3 0 100-6 3 3 0 000 6zM19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z"),
  help: I("M12 22a10 10 0 100-20 10 10 0 000 20zM9.1 9a3 3 0 015.8 1c0 2-3 3-3 3M12 17h.01"),
  user: I("M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2M12 11a4 4 0 100-8 4 4 0 000 8z"),
  sun: I("M12 17a5 5 0 100-10 5 5 0 000 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4"),
  moon: I("M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z"),
  search: I("M11 19a8 8 0 100-16 8 8 0 000 16zM21 21l-4.3-4.3"),
  logout: I("M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4M16 17l5-5-5-5M21 12H9"),
  star: I("M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8-6.2-3.3-6.2 3.3L7 14.2 2 9.3l6.9-1z"),
};
