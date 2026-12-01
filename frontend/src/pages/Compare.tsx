import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApi, useMany, type Company, type MetricsData } from "../api";
import { DASH, fmtMetric, frameworkLabel, metricLabel } from "../format";
import { Async, Sparkline, StatusChip } from "../ui";

const ROWS = ["revenue", "revenue_growth", "net_profit", "net_profit_parent", "net_profit_parent_growth", "gross_margin", "net_margin", "roe_parent", "roe", "roa", "debt_to_equity", "current_ratio", "altman_z_score", "piotroski_f_score", "operating_cash_flow", "free_cash_flow"];

export default function Compare() {
  const [params, setParams] = useSearchParams();
  const picked = (params.get("t") ?? "").split(",").map((s) => s.trim().toUpperCase()).filter(Boolean).slice(0, 4);
  const companies = useApi<Company[]>("/companies?limit=100");
  const paths = useMemo(() => picked.map((t) => `/companies/${t}/metrics`), [picked.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps
  const loaded = useMany<MetricsData>(paths, 4);

  const set = (next: string[]) => setParams(next.length ? { t: next.join(",") } : {});

  return (
    <>
      <div className="pagehead">
        <div>
          <h1>Compare companies</h1>
          <p className="sub">Pick two to four companies. Compare within one framework: banks and industrial companies use different metrics.</p>
        </div>
      </div>
      <Async state={companies} rows={3}>
        {(list) => {
          const info = new Map(list.map((c) => [c.ticker, c]));
          const first = info.get(picked[0]);
          const options = list.filter((c) => !picked.includes(c.ticker) && (!first || c.framework === first.framework));
          const mixed = new Set(picked.map((t) => info.get(t)?.framework)).size > 1;
          const years = picked.map((t) => (loaded.data[`/companies/${t}/metrics`]?.meta.years as number[] | undefined)?.slice(-1)[0]);
          const done = picked.length > 0 && picked.every((t) => loaded.data[`/companies/${t}/metrics`]);
          // A row nobody in the selection can report adds only noise: hide it and say so.
          const hasValue = (id: string) => picked.some((t, i) => {
            const m = loaded.data[`/companies/${t}/metrics`]?.data.metrics.find((x) => x.metric === id);
            const y = years[i];
            return !!m && !!y && m.by_year[String(y)]?.value !== null && m.by_year[String(y)]?.value !== undefined;
          });
          const rows = done ? ROWS.filter(hasValue) : ROWS;
          return (
            <div className="card">
              <div className="toolbar">
                {picked.map((t) => (
                  <span key={t} className="btn on">
                    <Link to={`/company/${t}`} style={{ color: "inherit" }}>{t}</Link>
                    <button style={{ background: "none", border: 0, color: "inherit", padding: 0 }} aria-label={`Remove ${t}`} onClick={() => set(picked.filter((x) => x !== t))}>✕</button>
                  </span>
                ))}
                {picked.length < 4 && (
                  <select className="input" value="" onChange={(e) => e.target.value && set([...picked, e.target.value])} aria-label="Add a company">
                    <option value="">+ Add company{first ? ` (${frameworkLabel(first.framework)})` : ""}</option>
                    {options.map((c) => <option key={c.ticker} value={c.ticker}>{c.ticker} · {c.name}</option>)}
                  </select>
                )}
              </div>
              {mixed && <div className="callout warn" style={{ marginBottom: 14 }}>These companies use different frameworks; some rows will not be comparable.</div>}
              {picked.length < 2 ? (
                <div className="empty">Add at least two companies to compare.</div>
              ) : (
                <div className="tablewrap">
                  <table className="t">
                    <thead>
                      <tr>
                        <th className="first">Metric (latest fiscal year)</th>
                        {picked.map((t, i) => <th key={t} className="r">{t}<div className="micro faint" style={{ textTransform: "none", letterSpacing: 0 }}>FY{years[i] ?? DASH}</div></th>)}
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((id) => (
                        <tr key={id}>
                          <td className="first">{metricLabel(id)}</td>
                          {picked.map((t, i) => {
                            const env = loaded.data[`/companies/${t}/metrics`];
                            const m = env?.data.metrics.find((x) => x.metric === id);
                            const y = years[i];
                            const cell = m && y ? m.by_year[String(y)] : undefined;
                            const hist = m ? Object.keys(m.by_year).sort().map((k) => m.by_year[k].value) : [];
                            return (
                              <td key={t} className="r">
                                {env ? (
                                  <div className="row" style={{ justifyContent: "flex-end", gap: 10 }}>
                                    <Sparkline values={hist} width={56} height={20} />
                                    <span className="num" style={{ minWidth: 84 }}>{cell ? fmtMetric(id, cell.value) : DASH}</span>
                                    {cell && cell.value === null && <StatusChip value={cell.status} />}
                                  </div>
                                ) : <span className="sk" style={{ display: "inline-block", width: 90, height: 14 }} />}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {done && rows.length < ROWS.length && <div className="small faint" style={{ marginTop: 12 }}>{ROWS.length - rows.length} metric rows are hidden because none of these companies can report them.</div>}
              <div className="small faint" style={{ marginTop: 12 }}>Amounts in VND billions. Each number is computed by the backend; sparklines show FY2022–FY2025.</div>
            </div>
          );
        }}
      </Async>
    </>
  );
}
