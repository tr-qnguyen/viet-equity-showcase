import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useApi, useWatchlist, type Company, type CoverageRow } from "../api";
import { frameworkLabel } from "../format";
import { Async, StatusChip } from "../ui";

type SortKey = "ticker" | "name" | "exchange" | "framework";

export default function Companies() {
  const companies = useApi<Company[]>("/companies?limit=100");
  const cov = useApi<CoverageRow[]>("/coverage");
  const [watch, toggle] = useWatchlist();
  const [q, setQ] = useState("");
  const [fw, setFw] = useState("all");
  const [ex, setEx] = useState("all");
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "ticker", dir: 1 });

  const coverage = useMemo(() => new Map((cov.env?.data ?? []).map((r) => [r.ticker, r.domains])), [cov.env]);

  return (
    <>
      <div className="pagehead">
        <div>
          <h1>Companies</h1>
          <p className="sub">The {companies.env?.data.length ?? 50} tracked companies. Open one for statements, ratios, peers, developments and the AI draft.</p>
        </div>
      </div>
      <Async state={companies} rows={8}>
        {(list) => {
          const fws = [...new Set(list.map((c) => c.framework))].sort();
          const exs = [...new Set(list.map((c) => c.exchange))].sort();
          const needle = q.trim().toLowerCase();
          const rows = list
            .filter((c) => (fw === "all" || c.framework === fw) && (ex === "all" || c.exchange === ex))
            .filter((c) => !needle || c.ticker.toLowerCase().includes(needle) || c.name.toLowerCase().includes(needle))
            .sort((a, b) => a[sort.key].localeCompare(b[sort.key]) * sort.dir);
          const head = (key: SortKey, label: string) => (
            <th className="sortable" onClick={() => setSort((s) => ({ key, dir: s.key === key ? (s.dir === 1 ? -1 : 1) : 1 }))} aria-sort={sort.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
              {label} {sort.key === key ? (sort.dir === 1 ? "▲" : "▼") : ""}
            </th>
          );
          return (
            <div className="card">
              <div className="toolbar">
                <input className="input" style={{ flex: "1 1 240px" }} placeholder="Filter by ticker or name" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter companies" />
                <select className="input" value={fw} onChange={(e) => setFw(e.target.value)} aria-label="Framework">
                  <option value="all">All frameworks</option>
                  {fws.map((f) => <option key={f} value={f}>{frameworkLabel(f)}</option>)}
                </select>
                <select className="input" value={ex} onChange={(e) => setEx(e.target.value)} aria-label="Exchange">
                  <option value="all">All exchanges</option>
                  {exs.map((f) => <option key={f}>{f}</option>)}
                </select>
                <span className="small faint">{rows.length} of {list.length}</span>
              </div>
              <div className="tablewrap">
                <table className="t">
                  <thead>
                    <tr>
                      <th aria-label="Watch" />
                      {head("ticker", "Ticker")}
                      {head("name", "Company")}
                      {head("exchange", "Exchange")}
                      {head("framework", "Framework")}
                      <th>Annual</th>
                      <th>Interim</th>
                      <th>Analysis</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((c) => {
                      const d = coverage.get(c.ticker);
                      return (
                        <tr key={c.ticker}>
                          <td>
                            <button className="btn" style={{ padding: "4px 8px", borderColor: "transparent", background: "none", color: watch.includes(c.ticker) ? "var(--ref)" : "var(--tx3)" }} onClick={() => toggle(c.ticker)} aria-label={`${watch.includes(c.ticker) ? "Remove" : "Add"} ${c.ticker} watchlist`} aria-pressed={watch.includes(c.ticker)}>
                              {watch.includes(c.ticker) ? "★" : "☆"}
                            </button>
                          </td>
                          <td><Link className="tk" to={`/company/${c.ticker}`}>{c.ticker}</Link></td>
                          <td>{c.name}</td>
                          <td className="muted">{c.exchange}</td>
                          <td className="muted">{frameworkLabel(c.framework)}</td>
                          <td>{d ? <StatusChip value={d.financial_annual} /> : null}</td>
                          <td>{d ? <StatusChip value={d.financial_interim} /> : null}</td>
                          <td>{d ? <StatusChip value={d.ai_analysis} /> : null}</td>
                        </tr>
                      );
                    })}
                    {rows.length === 0 && <tr><td colSpan={8} className="empty">No company matches the filters.</td></tr>}
                  </tbody>
                </table>
              </div>
            </div>
          );
        }}
      </Async>
    </>
  );
}
