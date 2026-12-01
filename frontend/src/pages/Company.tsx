import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useApi, useWatchlist, type Company } from "../api";
import { frameworkLabel } from "../format";
import { FrameworkIcon } from "../icons";
import { Async, Notes } from "../ui";
import Financials from "./company/Financials";
import Ratios from "./company/Ratios";
import Analyst from "./company/Analyst";
import Network from "./company/Network";
import { StatBand, PerformanceCharts } from "./company/Summary";
import { Description, Developments, Peers } from "./company/Others";
import CompanyNews from "./company/CompanyNews";
import Valuation from "./company/Valuation";

interface Readiness { companies: { ticker: string; invalid_years: number[]; attention: string[] }[] }

/** Shown only when the audit evidence says a stored year differs from the audited statements (e.g. VHM FY2025). */
function DataQualityNotice({ ticker }: { ticker: string }) {
  const state = useApi<Readiness>("/readiness");
  const row = state.env?.data?.companies.find((c) => c.ticker === ticker);
  if (!row || row.invalid_years.length === 0) return null;
  return (
    <div className="callout warn" role="note">
      Data quality: the stored statements for FY{row.invalid_years.join(", FY")} differ from the audited report, so the figures below for that year
      (and ratios built on them) are not reliable. The screener marks this company NOT_EVALUABLE until it is resolved.
    </div>
  );
}

const TABS = ["Overview", "Financials", "Ratios", "Valuation", "Peers", "Developments", "News", "Stock analysis"] as const;
const slug = (x: string) => (x === "Stock analysis" ? "analysis" : x.toLowerCase());
type Tab = (typeof TABS)[number];

export default function CompanyPage() {
  const { ticker = "" } = useParams();
  const t = ticker.toUpperCase();
  const state = useApi<Company>(`/companies/${t}`);
  const [params] = useSearchParams();
  const [tab, setTab] = useState<Tab>(TABS.find((x) => slug(x) === (params.get("tab") === "insights" ? "analysis" : params.get("tab"))) ?? "Overview");
  const [watch, toggle] = useWatchlist();

  return (
    <Async state={state} rows={5}>
      {(c, env) => (
        <>
          <div className="eyebrow"><Link to="/companies">Companies</Link> / {c.ticker}</div>
          <div className="pagehead" style={{ marginTop: 10, marginBottom: 16 }}>
            <div className="row" style={{ gap: 16, flexWrap: "nowrap", alignItems: "flex-start" }}>
              <FrameworkIcon framework={c.framework} />
              <div>
                <div className="row" style={{ gap: 12 }}>
                  <h1>{c.ticker}</h1>
                  <span className="chip c-off">{c.exchange}</span>
                  <span className="chip c-off">{frameworkLabel(c.framework)}</span>
                </div>
                <div className="muted" style={{ marginTop: 6, fontSize: 16 }}>{c.name}</div>
                <div className="small faint" style={{ marginTop: 4 }}>{[c.sector, c.sub_industry].filter((x, i, a) => x && a.indexOf(x) === i).join(" · ")}</div>
              </div>
            </div>
            <div className="row">
              <button className={`btn ${watch.includes(t) ? "on" : ""}`} onClick={() => toggle(t)} aria-pressed={watch.includes(t)}>
                {watch.includes(t) ? "★ Watching" : "☆ Watch"}
              </button>
              <Link className="btn primary" to={`/compare?t=${t}`}>Compare</Link>
            </div>
          </div>
          <Notes notes={env.notes} />

          <DataQualityNotice ticker={t} />
          <StatBand ticker={t} />

          <div className="tabs" role="tablist">
            {TABS.map((x) => (
              <button key={x} role="tab" aria-selected={tab === x} className={tab === x ? "active" : ""} onClick={() => setTab(x)}>{x}</button>
            ))}
          </div>
          <div className="tabpane" key={tab} role="tabpanel">
            {tab === "Overview" && (
              <div className="stack">
                <Description ticker={t} company={c} />
                <PerformanceCharts ticker={t} />
                <div className="panel">
                  <div className="cardhead"><h3>Supply &amp; industry network</h3><span className="small faint">verified links only</span></div>
                  <Network ticker={t} company={c} />
                </div>
              </div>
            )}
            {tab === "Financials" && <Financials ticker={t} />}
            {tab === "Ratios" && <Ratios ticker={t} />}
            {tab === "Valuation" && <Valuation ticker={t} />}
            {tab === "Peers" && <Peers ticker={t} />}
            {tab === "Developments" && <Developments ticker={t} />}
            {tab === "News" && <CompanyNews ticker={t} />}
            {tab === "Stock analysis" && <Analyst ticker={t} />}
          </div>
        </>
      )}
    </Async>
  );
}
