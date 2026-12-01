import { useMemo } from "react";
import { Link } from "react-router-dom";
import { useApi, useMany, type Company, type MetricsData } from "./api";
import { fmtPct } from "./format";

interface Item {
  ticker: string;
  value: number;
  year: string;
}

/** Moving strip of tickers. It shows reported net-profit growth, not prices: no licensed price source exists. */
export default function TickerTape() {
  const companies = useApi<Company[]>("/companies?limit=100");
  const list = companies.env?.data ?? [];
  const paths = useMemo(() => list.map((c) => `/companies/${c.ticker}/metrics`), [list]);
  const loaded = useMany<MetricsData>(paths, 6);

  const allItems: Item[] = useMemo(
    () =>
      list.flatMap((c) => {
        const m = loaded.data[`/companies/${c.ticker}/metrics`]?.data.metrics.find((x) => x.metric === "net_profit_growth");
        if (!m) return [];
        const years = Object.keys(m.by_year).sort();
        for (let i = years.length - 1; i >= 0; i--) {
          const cell = m.by_year[years[i]];
          if (cell.value !== null && cell.status === "ok") return [{ ticker: c.ticker, value: cell.value, year: years[i] }];
        }
        return [];
      }),
    [list, loaded.data],
  );
  const year = allItems.reduce((a, b) => (b.year > a ? b.year : a), "");
  // A ticker whose newest year has no usable growth (e.g. a loss in the base year) is left out, never shown with an older year under this FY label.
  const items = useMemo(() => allItems.filter((it) => it.year === year), [allItems, year]);
  const row = (suffix: string) =>
    items.map((it) => (
      <Link key={it.ticker + suffix} to={`/company/${it.ticker}`} className="tape-item" title={`${it.ticker}: net profit growth FY${it.year} (reported fundamentals, not a price move)`}>
        <b>{it.ticker}</b>
        <span className={`badge ${it.value >= 0 ? "up" : "dn"}`}>{it.value >= 0 ? "▲" : "▼"} {fmtPct(Math.abs(it.value))}</span>
      </Link>
    ));

  return (
    <div className="tape" role="region" aria-label="Net profit growth by company">
      <div className="tape-label">Net profit growth{year ? ` · FY${year}` : ""}</div>
      <div className="tape-window">
        {items.length === 0 ? (
          <div className="faint small" style={{ padding: "10px 20px" }}>Loading…</div>
        ) : (
          <div className="tape-track" style={{ ["--tape-dur" as string]: `${Math.max(60, items.length * 3.2)}s` }}>
            {row("a")}
            <span aria-hidden="true" style={{ display: "contents" }}>{row("b")}</span>
          </div>
        )}
      </div>
    </div>
  );
}
