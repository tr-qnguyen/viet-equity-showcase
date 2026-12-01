import { useApi, type Metric, type MetricsData } from "../../api";
import { DASH, fmtBn, fmtInt, fmtMetric, fmtPct, metricLabel } from "../../format";
import { BarChart, Legend, LineChart, type Series } from "../../charts";
import { Async, StatusChip } from "../../ui";

function pick(metrics: Metric[], ids: string[]): Metric | undefined {
  return ids.map((id) => metrics.find((m) => m.metric === id)).find((m) => m && Object.values(m.by_year).some((c) => c.value !== null));
}
function latestYear(m: Metric): string | null {
  const ys = Object.keys(m.by_year).sort().filter((y) => m.by_year[y].value !== null);
  return ys.length ? ys[ys.length - 1] : null;
}

export function StatBand({ ticker }: { ticker: string }) {
  const state = useApi<MetricsData>(`/companies/${ticker}/metrics`);
  return (
    <Async state={state} rows={2}>
      {(d) => {
        const ms = d.metrics;
        const specs: { m?: Metric; label?: string; growth?: string }[] = [
          { m: pick(ms, ["revenue", "net_profit"]), growth: "revenue_growth" },
          { m: pick(ms, ["net_profit_parent", "net_profit"]), growth: "net_profit_parent_growth" },
          { m: pick(ms, ["roe_parent", "roe"]) },
          { m: pick(ms, ["net_margin"]) },
          { m: pick(ms, ["debt_to_equity"]) },
          { m: pick(ms, ["piotroski_f_score"]) },
        ];
        const seen = new Set<string>();
        const shown = specs.filter((s) => s.m && !seen.has(s.m.metric) && seen.add(s.m.metric));
        return (
          <div className="statband">
            {shown.map((s, i) => {
              const m = s.m!;
              const y = latestYear(m)!;
              const g = s.growth ? ms.find((x) => x.metric === s.growth)?.by_year[y]?.value ?? null : null;
              const unitBn = m.unit.startsWith("VND");
              return (
                <div key={m.metric} style={{ ["--i" as string]: i }}>
                  <div className="label">{metricLabel(m.metric)}</div>
                  <div className="value num">{fmtMetric(m.metric, m.by_year[y].value)}</div>
                  <div className="sub">
                    <span>FY{y}{unitBn ? " · VND bn" : ""}</span>
                    {g !== null && <span className="delta" style={{ color: g >= 0 ? "var(--up)" : "var(--dn)" }}>{g >= 0 ? "▲" : "▼"} {fmtPct(Math.abs(g))}</span>}
                    {m.by_year[y].status !== "ok" && <StatusChip value={m.by_year[y].status} />}
                  </div>
                </div>
              );
            })}
          </div>
        );
      }}
    </Async>
  );
}

export function PerformanceCharts({ ticker }: { ticker: string }) {
  const state = useApi<MetricsData>(`/companies/${ticker}/metrics`);
  return (
    <Async state={state} rows={6}>
      {(d, env) => {
        const years = ((env.meta.years as number[]) ?? []).map(String);
        const vals = (m?: Metric) => years.map((y) => m?.by_year[y]?.value ?? null);
        const bars: Series[] = [];
        const rev = pick(d.metrics, ["revenue"]);
        const prof = pick(d.metrics, ["net_profit_parent", "net_profit"]);
        if (rev) bars.push({ name: metricLabel(rev.metric), color: "#22d3ee", values: vals(rev) });
        if (prof) bars.push({ name: metricLabel(prof.metric), color: "#fbbf24", values: vals(prof) });
        const lines: Series[] = [];
        const roe = pick(d.metrics, ["roe_parent", "roe"]);
        const nm = pick(d.metrics, ["net_margin"]);
        const roa = pick(d.metrics, ["roa"]);
        if (roe) lines.push({ name: metricLabel(roe.metric), color: "#34d399", values: vals(roe) });
        if (nm) lines.push({ name: metricLabel(nm.metric), color: "#f472b6", values: vals(nm) });
        if (roa) lines.push({ name: metricLabel(roa.metric), color: "#fb923c", values: vals(roa) });
        return (
          <div className="grid g2">
            <div className="panel">
              <div className="cardhead"><h3>Revenue &amp; profit</h3><span className="small faint">VND billions · annual</span></div>
              {bars.length ? bars.map((s) => (
                <div key={s.name} style={{ marginTop: 6 }}>
                  <div className="row small muted" style={{ gap: 6 }}><i style={{ width: 10, height: 10, borderRadius: 3, background: s.color, display: "inline-block" }} />{s.name}</div>
                  <BarChart categories={years.map((y) => `FY${y}`)} series={[s]} fmt={(n) => (n === null ? DASH : fmtBn(n))} tickFmt={(n) => fmtInt(n / 1e9)} height={bars.length > 1 ? 150 : 230} />
                </div>
              )) : <div className="empty">No revenue or profit stored.</div>}
              {!rev && <div className="small faint" style={{ marginTop: 8 }}>This company type reports no comparable revenue line.</div>}
            </div>
            <div className="panel">
              <div className="cardhead"><h3>Returns &amp; margin</h3><span className="small faint">percent · annual</span></div>
              {lines.length ? <><LineChart categories={years.map((y) => `FY${y}`)} series={lines} fmt={(n) => (n === null ? DASH : fmtPct(n))} tickFmt={(n) => `${Math.round(n * 100)}%`} /><Legend series={lines} /></> : <div className="empty">No ratio values stored.</div>}
            </div>
          </div>
        );
      }}
    </Async>
  );
}
