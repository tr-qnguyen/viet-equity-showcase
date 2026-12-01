import { useMemo } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMany, type Company, type Metric, type MetricsData } from "./api";
import { BarChart, Legend, LineChart, RankBars, Scatter, type Series } from "./charts";
import { DASH, fmtBn, fmtInt, fmtPct, frameworkColor, frameworkShort, metricLabel } from "./format";
import { Bar } from "./ui";

const pick = (ms: Metric[], ids: string[]) => ids.map((id) => ms.find((m) => m.metric === id)).find((m) => m && Object.values(m.by_year).some((c) => c.value !== null));

/** Four chart panes and a symbol list, in the spirit of a multi-chart terminal. Everything plotted is reported fundamentals. */
export default function Workspace({ companies, ticker, onTicker }: { companies: Company[]; ticker: string; onTicker: (t: string) => void }) {
  const nav = useNavigate();
  const paths = useMemo(() => companies.map((c) => `/companies/${c.ticker}/metrics`), [companies]);
  const loaded = useMany<MetricsData>(paths, 8);
  const total = companies.length;
  const done = loaded.done >= total;

  const years = useMemo(() => {
    const s = new Set<string>();
    Object.values(loaded.data).forEach((e) => ((e.meta.years as number[]) ?? []).forEach((y) => s.add(String(y))));
    return [...s].sort();
  }, [loaded.data]);
  const fy = years[years.length - 1];

  const rows = useMemo(() => {
    if (!fy) return [];
    return companies.map((c) => {
      const ms = loaded.data[`/companies/${c.ticker}/metrics`]?.data.metrics ?? [];
      const v = (id: string) => {
        const cell = ms.find((m) => m.metric === id)?.by_year[fy];
        return cell && cell.status === "ok" ? cell.value : null;
      };
      return { c, roe: v("roe_parent") ?? v("roe"), roa: v("roa"), growth: v("net_profit_growth"), legacyRoe: v("roe") };
    });
  }, [companies, loaded.data, fy]);

  const company = companies.find((c) => c.ticker === ticker);
  const env = loaded.data[`/companies/${ticker}/metrics`];
  const cats = ((env?.meta.years as number[]) ?? []).map((y) => `FY${y}`);
  const yrs = ((env?.meta.years as number[]) ?? []).map(String);
  const vals = (m?: Metric) => yrs.map((y) => m?.by_year[y]?.value ?? null);
  const ms = env?.data.metrics ?? [];

  const revenue = pick(ms, ["revenue", "net_profit"]);
  const profit = pick(ms, ["net_profit_parent", "net_profit"]);
  const barSeries: Series[] = [];
  if (revenue) barSeries.push({ name: metricLabel(revenue.metric), color: "#22d3ee", values: vals(revenue) });
  if (profit && profit.metric !== revenue?.metric) barSeries.push({ name: metricLabel(profit.metric), color: "#fbbf24", values: vals(profit) });
  const lineSeries: Series[] = [];
  const roe = pick(ms, ["roe_parent", "roe"]);
  const nm = pick(ms, ["net_margin"]);
  const roa = pick(ms, ["roa"]);
  if (roe) lineSeries.push({ name: metricLabel(roe.metric), color: "#34d399", values: vals(roe) });
  if (nm) lineSeries.push({ name: metricLabel(nm.metric), color: "#f472b6", values: vals(nm) });
  if (roa) lineSeries.push({ name: metricLabel(roa.metric), color: "#fb923c", values: vals(roa) });

  const ranked = rows.filter((r) => r.growth !== null).sort((a, b) => (b.growth as number) - (a.growth as number));
  // Top 8 + bottom 4; with 12 or fewer companies (online demo) each one once, or the two ends overlap and repeat.
  const rankItems = (ranked.length > 12 ? [...ranked.slice(0, 8), ...ranked.slice(-4)] : ranked).map((r) => ({ label: r.c.ticker, value: r.growth as number }));
  const dots = rows
    .filter((r) => r.roa !== null && r.legacyRoe !== null)
    .map((r) => ({ id: r.c.ticker, label: r.c.ticker, title: `${r.c.ticker} · ${frameworkShort(r.c.framework)}`, x: r.roa as number, y: r.legacyRoe as number, color: frameworkColor(r.c.framework) }));
  const fwList = [...new Set(companies.map((c) => c.framework))];

  return (
    <div className="wsframe">
      <div className="wsinner">
        <div className="wstop">
          <select className="input" value={ticker} onChange={(e) => onTicker(e.target.value)} aria-label="Company">
            {companies.map((c) => <option key={c.ticker} value={c.ticker}>{c.ticker} · {c.name}</option>)}
          </select>
          {fy && <span className="chip c-info">FY{fy} · annual</span>}
          <span className="chip c-off">fundamentals, not prices</span>
          <span style={{ flex: 1 }} />
          <Link className="btn" to={`/company/${ticker}`}>Open company</Link>
          <Link className="btn primary" to={`/company/${ticker}?tab=analysis`}>Stock analysis</Link>
        </div>

        {!done && (
          <div style={{ margin: "4px 0 12px" }}>
            <div className="small muted" style={{ marginBottom: 6 }}>Loading company data… {loaded.done} / {total}</div>
            <Bar pct={(loaded.done / Math.max(total, 1)) * 100} />
          </div>
        )}

        <div className="wsgrid">
          <div className="wspanes">
            <div className="pane">
              <h4>{ticker} · {barSeries.map((s) => s.name).join(" & ") || "Revenue"}</h4>
              <div className="sub2">VND billions</div>
              {barSeries.length ? <><BarChart categories={cats} series={barSeries} fmt={(n) => (n === null ? DASH : fmtBn(n))} tickFmt={(n) => fmtInt(n / 1e9)} height={190} /><Legend series={barSeries} /></> : <div className="empty">{done ? "No values stored." : "Loading…"}</div>}
            </div>
            <div className="pane">
              <h4>{ticker} · Returns and margin</h4>
              <div className="sub2">percent</div>
              {lineSeries.length ? <><LineChart categories={cats} series={lineSeries} fmt={(n) => (n === null ? DASH : fmtPct(n))} tickFmt={(n) => `${Math.round(n * 100)}%`} height={190} /><Legend series={lineSeries} /></> : <div className="empty">{done ? "No values stored." : "Loading…"}</div>}
            </div>
            <div className="pane">
              <h4>Net profit growth · strongest and weakest</h4>
              <div className="sub2">FY{fy ?? ""} · bars clipped at ±100%</div>
              {rankItems.length ? <RankBars items={rankItems} fmt={(n) => fmtPct(n)} clampAt={1} /> : <div className="empty">Loading…</div>}
            </div>
            <div className="pane">
              <h4>ROE against ROA · every company</h4>
              <div className="sub2">total basis, colour = industry</div>
              {dots.length ? (
                <>
                  <Scatter dots={dots} xName="ROA" yName="ROE" xFmt={(n) => fmtPct(n)} yFmt={(n) => fmtPct(n)} onPick={(t) => { onTicker(t); }} height={190} />
                  <div className="legend" style={{ marginTop: 6 }}>{fwList.map((f) => <span key={f}><i style={{ background: frameworkColor(f) }} />{frameworkShort(f)}</span>)}</div>
                </>
              ) : <div className="empty">Loading…</div>}
            </div>
          </div>

          <aside className="wslist" aria-label="Companies">
            <div className="wslist-head"><span>Symbol</span><span>ROE</span><span>Profit growth</span></div>
            <div className="wslist-body">
              {rows.map((r) => (
                <button key={r.c.ticker} className={`wsrow${r.c.ticker === ticker ? " sel" : ""}`} onClick={() => onTicker(r.c.ticker)} onDoubleClick={() => nav(`/company/${r.c.ticker}`)} title={`${r.c.name} — double-click to open`}>
                  <span className="sy"><i style={{ background: frameworkColor(r.c.framework) }} />{r.c.ticker}</span>
                  <span className="num">{r.roe === null ? DASH : fmtPct(r.roe)}</span>
                  <span className={`badge ${r.growth === null ? "" : r.growth >= 0 ? "up" : "dn"}`}>{r.growth === null ? DASH : `${r.growth >= 0 ? "▲" : "▼"} ${fmtPct(Math.abs(r.growth))}`}</span>
                </button>
              ))}
            </div>
            <div className="small faint" style={{ padding: "8px 12px" }}>{company ? `${company.name}` : ""}</div>
          </aside>
        </div>
      </div>
    </div>
  );
}
