import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useApi, useMany, type Company, type MetricsData } from "../api";
import { DASH, fmtMetric, frameworkLabel } from "../format";
import { Async, Bar, StatusChip } from "../ui";

const COLS = ["net_profit_parent_growth", "roe_parent", "debt_to_equity", "net_margin", "roa", "altman_z_score", "piotroski_f_score"] as const;
const SHORT: Record<string, string> = {
  net_profit_parent_growth: "Parent profit growth",
  roe_parent: "ROE (parent)",
  debt_to_equity: "Debt / equity",
  net_margin: "Net margin",
  roa: "ROA",
  altman_z_score: "Altman Z″",
  piotroski_f_score: "Piotroski",
};

interface Row {
  c: Company;
  year: string | null;
  v: Record<string, number | null>;
  s: Record<string, string>;
}

export default function Screener() {
  const companies = useApi<Company[]>("/companies?limit=100");
  const list = companies.env?.data ?? [];
  const paths = useMemo(() => list.map((c) => `/companies/${c.ticker}/metrics`), [list]);
  const loaded = useMany<MetricsData>(paths, 6);

  const [minGrowth, setMinGrowth] = useState("");
  const [minRoe, setMinRoe] = useState("");
  const [maxDe, setMaxDe] = useState("");
  const [fw, setFw] = useState("all");
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 }>({ key: "ticker", dir: 1 });

  const rows: Row[] = useMemo(
    () =>
      list.flatMap((c) => {
        const env = loaded.data[`/companies/${c.ticker}/metrics`];
        if (!env) return [];
        const years: number[] = env.meta.years ?? [];
        const year = years.length ? String(years[years.length - 1]) : null;
        const v: Record<string, number | null> = {};
        const s: Record<string, string> = {};
        env.data.metrics.forEach((m) => {
          const cell = year ? m.by_year[year] : undefined;
          v[m.metric] = cell?.value ?? null;
          s[m.metric] = cell?.status ?? "missing";
        });
        return [{ c, year, v, s }];
      }),
    [list, loaded.data],
  );

  const num = (t: string) => (t.trim() === "" || Number.isNaN(Number(t)) ? null : Number(t));
  const g = num(minGrowth), r = num(minRoe), d = num(maxDe);
  const shown = rows
    .filter((x) => fw === "all" || x.c.framework === fw)
    .filter((x) => g === null || (x.v.net_profit_parent_growth !== null && x.v.net_profit_parent_growth !== undefined && x.v.net_profit_parent_growth * 100 >= g))
    .filter((x) => r === null || (x.v.roe_parent !== null && x.v.roe_parent !== undefined && x.v.roe_parent * 100 >= r))
    .filter((x) => d === null || (x.v.debt_to_equity !== null && x.v.debt_to_equity !== undefined && x.v.debt_to_equity <= d))
    .sort((a, b) => {
      if (sort.key === "ticker") return a.c.ticker.localeCompare(b.c.ticker) * sort.dir;
      const av = a.v[sort.key], bv = b.v[sort.key];
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      return (av - bv) * sort.dir;
    });

  const total = list.length;
  const fws = [...new Set(list.map((c) => c.framework))].sort();
  const th = (key: string, label: string, right = true) => (
    <th key={key} className={`sortable ${right ? "r" : ""}`} onClick={() => setSort((s) => ({ key, dir: s.key === key ? (s.dir === 1 ? -1 : 1) : -1 }))} aria-sort={sort.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
      {label} {sort.key === key ? (sort.dir === 1 ? "▲" : "▼") : ""}
    </th>
  );

  return (
    <>
      <div className="pagehead">
        <div>
          <h1>Screener</h1>
          <p className="sub">Latest annual metrics for every tracked company, calculated by the backend. Set your own limits below; nothing here is a buy or sell signal.</p>
        </div>
      </div>

      <div className="callout warn" style={{ marginBottom: 16 }}>
        The backend's official PASS / FAIL screen is not available through the API yet, so this table filters stored metric values with limits you type. Financial institutions have no parent-ROE or leverage figures until their mappings are verified.
      </div>

      <div className="card">
        <div className="toolbar">
          <label className="row small muted">Parent profit growth ≥ <input className="input" style={{ width: 84 }} inputMode="decimal" placeholder="%" value={minGrowth} onChange={(e) => setMinGrowth(e.target.value)} /></label>
          <label className="row small muted">ROE (parent) ≥ <input className="input" style={{ width: 84 }} inputMode="decimal" placeholder="%" value={minRoe} onChange={(e) => setMinRoe(e.target.value)} /></label>
          <label className="row small muted">Debt / equity ≤ <input className="input" style={{ width: 84 }} inputMode="decimal" placeholder="×" value={maxDe} onChange={(e) => setMaxDe(e.target.value)} /></label>
          <select className="input" value={fw} onChange={(e) => setFw(e.target.value)} aria-label="Framework">
            <option value="all">All frameworks</option>
            {fws.map((f) => <option key={f} value={f}>{frameworkLabel(f)}</option>)}
          </select>
          <button className="btn" onClick={() => { setMinGrowth("10"); setMinRoe("15"); setMaxDe("2"); }}>Use project thresholds (10% · 15% · 2×)</button>
          <button className="btn" onClick={() => { setMinGrowth(""); setMinRoe(""); setMaxDe(""); setFw("all"); }}>Clear</button>
        </div>
        {loaded.done < total && total > 0 && (
          <div style={{ marginBottom: 14 }}>
            <div className="small muted" style={{ marginBottom: 6 }}>Loading metrics… {loaded.done} / {total}</div>
            <Bar pct={(loaded.done / total) * 100} />
          </div>
        )}
        <Async state={companies} rows={4}>
          {() => (
            <div className="tablewrap">
              <table className="t">
                <thead>
                  <tr>
                    {th("ticker", "Ticker", false)}
                    <th>Framework</th>
                    <th>FY</th>
                    {COLS.map((c) => th(c, SHORT[c]))}
                    <th>ROE status</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((x) => (
                    <tr key={x.c.ticker}>
                      <td><Link className="tk" to={`/company/${x.c.ticker}`}>{x.c.ticker}</Link></td>
                      <td className="muted">{frameworkLabel(x.c.framework)}</td>
                      <td className="muted">{x.year ?? DASH}</td>
                      {COLS.map((c) => <td key={c} className="r num">{fmtMetric(c, x.v[c])}</td>)}
                      <td><StatusChip value={x.s.roe_parent} /></td>
                    </tr>
                  ))}
                  {shown.length === 0 && loaded.done >= total && <tr><td colSpan={11} className="empty">No company meets these limits.</td></tr>}
                </tbody>
              </table>
            </div>
          )}
        </Async>
        <div className="small faint" style={{ marginTop: 12 }}>{shown.length} of {rows.length} loaded companies shown. Values are for the latest fiscal year; empty cells mean the metric is not evaluable for that company.</div>
      </div>
    </>
  );
}
