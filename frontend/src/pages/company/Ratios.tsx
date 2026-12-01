import { useEffect, useRef, useState } from "react";
import { useApi, type Metric, type MetricsData } from "../../api";
import { DASH, fmtBn, fmtMetric, fmtPct, fmtScore, METRICS, metricLabel } from "../../format";
import { Async, Notes, Sparkline, StatusChip } from "../../ui";
import CustomFormulas from "./CustomFormulas";

const HEADLINE = ["roe_parent", "roa", "net_margin", "debt_to_equity", "altman_z_score", "piotroski_f_score", "net_profit_parent_growth", "revenue_growth"];

function latest(m: Metric): { year: string; cell: Metric["by_year"][string] } | null {
  const years = Object.keys(m.by_year).sort();
  for (let i = years.length - 1; i >= 0; i--) {
    const c = m.by_year[years[i]];
    if (c.value !== null) return { year: years[i], cell: c };
  }
  const last = years[years.length - 1];
  return last ? { year: last, cell: m.by_year[last] } : null;
}

export default function Ratios({ ticker }: { ticker: string }) {
  const state = useApi<MetricsData>(`/companies/${ticker}/metrics`);
  const [open, setOpen] = useState<string | null>(null);

  return (
    <Async state={state} rows={8}>
      {(data, env) => {
        const byId = new Map(data.metrics.map((m) => [m.metric, m]));
        const head = HEADLINE.map((id) => byId.get(id)).filter((m): m is Metric => !!m);
        const rest = data.metrics.filter((m) => !HEADLINE.includes(m.metric));
        const years = (env.meta.years as number[] | undefined) ?? [];
        const sel = open ? byId.get(open) : undefined;
        return (
          <>
            <div className="row" style={{ marginBottom: 16 }}>
              <span className="small faint">Scope by year</span>
              {years.map((y) => <span key={y} className="row" style={{ gap: 6 }}><span className="micro faint">{y}</span><StatusChip value={env.meta.scope_status_by_year?.[y]} /></span>)}
            </div>
            <div className="metricrow stagger">
              {head.map((m, i) => <MetricCard key={m.metric} m={m} i={i} onOpen={() => setOpen(m.metric)} />)}
            </div>

            <div className="card" style={{ marginTop: 16 }}>
              <div className="cardhead"><h3>All metrics by year</h3><span className="small faint">click a row for the definition</span></div>
              <div className="tablewrap">
                <table className="t">
                  <thead><tr><th className="first">Metric</th>{years.map((y) => <th key={y} className="r">{y}</th>)}<th className="r">Trend</th></tr></thead>
                  <tbody>
                    {[...head, ...rest].map((m) => (
                      <tr key={m.metric} style={{ cursor: "pointer" }} onClick={() => setOpen(m.metric)} tabIndex={0}
                          aria-label={`${metricLabel(m.metric)}: show definition`}
                          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen(m.metric); } }}>
                        <td className="first">{metricLabel(m.metric)}</td>
                        {years.map((y) => {
                          const c = m.by_year[String(y)];
                          return <td key={y} className="r num" style={{ color: c && c.value === null ? "var(--tx3)" : undefined }}>{c ? fmtMetric(m.metric, c.value) : DASH}</td>;
                        })}
                        <td className="r"><Sparkline values={years.map((y) => m.by_year[String(y)]?.value ?? null)} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Notes notes={env.notes} />
            </div>

            <CustomFormulas ticker={ticker} metrics={data.metrics} years={years} />

            <SectorMetrics sm={data.sector_metrics} />

            {Object.keys(data.data_quality ?? {}).length > 0 && (
              <div className="card" style={{ marginTop: 16 }}>
                <div className="cardhead"><h3>Data-quality findings</h3></div>
                <div className="row">
                  {Object.entries(data.data_quality).map(([k, v]) => <span key={k} className={`chip ${k === "ERROR" ? "c-bad" : k === "WARNING" ? "c-warn" : "c-off"}`}>{k} · {v}</span>)}
                </div>
              </div>
            )}

            {sel && <Drawer m={sel} years={years} meta={env.meta} onClose={() => setOpen(null)} />}
          </>
        );
      }}
    </Async>
  );
}

function MetricCard({ m, i, onOpen }: { m: Metric; i: number; onOpen: () => void }) {
  const l = latest(m);
  const years = Object.keys(m.by_year).sort();
  return (
    <button className="card hover mcard" style={{ ["--i" as string]: i }} onClick={onOpen}>
      <div className="mhead"><span className="small muted" title={metricLabel(m.metric)}>{metricLabel(m.metric)}</span><StatusChip value={l?.cell.status} /></div>
      <div className="mbody">
        <div><div className="num mval">{l ? fmtMetric(m.metric, l.cell.value) : DASH}</div><div className="micro faint">{l ? `FY${l.year}` : ""}</div></div>
        <Sparkline values={years.map((y) => m.by_year[y].value)} width={56} height={22} />
      </div>
    </button>
  );
}

function Drawer({ m, years, meta, onClose }: { m: Metric; years: number[]; meta: Record<string, any>; onClose: () => void }) {
  const how = METRICS[m.metric]?.how;
  const close = useRef<HTMLButtonElement>(null);
  const closeFn = useRef(onClose);
  closeFn.current = onClose;
  useEffect(() => {                         // keyboard users land in the dialog and can leave it with Escape
    const back = document.activeElement as HTMLElement | null;
    close.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") closeFn.current(); };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); back?.focus?.(); };
  }, []);
  return (
    <>
      <div className="overlay" style={{ background: "rgba(0,0,0,.35)", zIndex: 80 }} onMouseDown={onClose} />
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={`${metricLabel(m.metric)} details`}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <span className="eyebrow">How it is calculated</span>
          <button ref={close} className="btn" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <h3 style={{ margin: "14px 0 10px" }}>{metricLabel(m.metric)}</h3>
        <p className="muted" style={{ lineHeight: 1.6 }}>
          {how ?? "Computed by the Python backend (calculation engine). A detailed written definition for this metric is not exposed by the API yet, so none is shown here."}
        </p>
        <div className="row" style={{ marginTop: 12 }}>
          <span className="chip c-off">origin: {m.origin.replace(/_/g, " ")}</span>
          <span className="chip c-off">unit: {m.unit}</span>
        </div>
        <h4 style={{ margin: "24px 0 8px" }}>By year</h4>
        <table className="t">
          <thead><tr><th>Year</th><th className="r">Value</th><th>Status</th></tr></thead>
          <tbody>
            {years.map((y) => {
              const c = m.by_year[String(y)];
              return (
                <tr key={y}>
                  <td>{y}</td>
                  <td className="r num">{c ? fmtMetric(m.metric, c.value) : DASH}</td>
                  <td>{c ? <StatusChip value={c.status} /> : null}{c?.reason && <div className="small faint" style={{ marginTop: 4 }}>{c.reason}</div>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <h4 style={{ margin: "24px 0 8px" }}>Provenance</h4>
        <div className="small muted" style={{ lineHeight: 1.8 }}>
          {years.map((y) => (
            <div key={y}>FY{y}: {meta.scope_status_by_year?.[y] ?? "scope n/a"} · {meta.period_status_by_year?.[y] ?? "period n/a"}</div>
          ))}
        </div>
      </aside>
    </>
  );
}

function SectorMetrics({ sm }: { sm: MetricsData["sector_metrics"] }) {
  if (!sm || sm.status === "not_applicable") return null;
  const years = Object.keys(sm.by_year ?? {}).sort();
  const y = years[years.length - 1];
  const items = y ? Object.entries(sm.by_year[y]).filter(([, v]) => v && typeof v === "object" && "label" in v) : [];
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="cardhead"><h3>Sector metrics {y ? `· FY${y}` : ""}</h3><StatusChip value={sm.status} /></div>
      {items.length === 0 ? (
        <div className="empty">{sm.reason ?? "No sector metrics available."}</div>
      ) : (
        <div className="tablewrap">
          <table className="t">
            <thead><tr><th>Metric</th><th>Definition (from the engine)</th><th className="r">Value</th><th>Status</th></tr></thead>
            <tbody>
              {items.map(([k, v]: [string, any]) => (
                <tr key={k}>
                  <td>{v.label_en ?? v.label}</td>
                  <td className="muted small">{v.definition_en ?? v.definition}</td>
                  <td className="r num">{v.value === null || v.value === undefined ? DASH : v.unit === "ratio" ? fmtPct(v.value) : v.unit?.startsWith("VND") ? fmtBn(v.value) : fmtScore(v.value)}</td>
                  <td><StatusChip value={v.status} />{v.reason && <div className="small faint">{v.reason}</div>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="small faint" style={{ marginTop: 12 }}>Internal consistency checks only; not reconciled with audited statements. Not the regulatory NPL, CAR or LDR.</div>
    </div>
  );
}
