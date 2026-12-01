import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import AiBanner from "../AiBanner";
import { useApi, useMany, useWatchlist, type Company, type CoverageRow } from "../api";
import { frameworkLabel } from "../format";
import Heatmap from "../Heatmap";
import { FrameworkIcon } from "../icons";
import { Async, CountUp, StatusChip } from "../ui";
import Workspace from "../Workspace";

function count(rows: CoverageRow[], domain: string, status: string) {
  return rows.filter((r) => r.domains[domain] === status).length;
}

interface Dev {
  development_id: string;
  name: string;
  location?: string;
  en?: { name?: string; location?: string } | null;
  current_status?: { status: string; effective_date?: string };
  ticker: string;
}

export default function Dashboard() {
  const cov = useApi<CoverageRow[]>("/coverage");
  const companies = useApi<Company[]>("/companies?limit=100");
  const [watch] = useWatchlist();
  const [ticker, setTicker] = useState("FPT");
  const list = companies.env?.data ?? [];
  useEffect(() => {
    if (list.length && !list.some((c) => c.ticker === ticker)) setTicker(watch[0] ?? list[0].ticker);
  }, [list, ticker, watch]);

  return (
    <>
      <div className="hero">
        <Async state={companies} rows={3}>{(l) => <AiBanner companies={l} ticker={ticker} onTicker={setTicker} />}</Async>
      </div>

      <div style={{ marginTop: 16 }}>
        <Async state={companies} rows={8}>{(l) => <Workspace companies={l} ticker={ticker} onTicker={setTicker} />}</Async>
      </div>

      <div className="panel" style={{ marginTop: 16 }}>
        <div className="cardhead">
          <h3>Fundamental heatmap</h3>
          <span className="small faint">size and colour come from reported fundamentals</span>
        </div>
        <Async state={companies} rows={8}>{(l) => <Heatmap companies={l} />}</Async>
      </div>

      <Async state={cov} rows={2}>
        {(rows) => {
          const total = rows.length;
          return (
            <div className="statband" style={{ marginTop: 16 }}>
              {[
                { label: "Companies tracked", value: total, sub: "3 exchanges · ICB classified" },
                { label: "Annual statements", value: count(rows, "financial_annual", "OK"), of: total, sub: "FY2022–2025, status OK" },
                { label: "With developments", value: count(rows, "developments", "OK"), of: total, sub: "projects, contracts, capacity" },
                { label: "With market prices", value: count(rows, "market_data", "OK"), of: total, sub: "no licensed price source" },
              ].map((k, i) => (
                <div key={k.label} style={{ ["--i" as string]: i }}>
                  <div className="label">{k.label}</div>
                  <div className="value num"><CountUp to={k.value} />{k.of ? <span className="faint" style={{ fontSize: 20, fontWeight: 600 }}> / {k.of}</span> : null}</div>
                  <div className="sub">{k.sub}</div>
                </div>
              ))}
            </div>
          );
        }}
      </Async>

      <div className="ws" style={{ marginTop: 16 }}>
        <div className="panel span-4">
          <div className="cardhead"><h3>Watchlist</h3><span className="small faint">this browser</span></div>
          {watch.length === 0 ? (
            <div className="empty">Empty. Open a company and press ☆ Watch.</div>
          ) : (
            <div className="row">{watch.map((t) => <Link key={t} className="btn" to={`/company/${t}`}>{t}</Link>)}</div>
          )}
        </div>

        <div className="panel span-8">
          <div className="cardhead"><h3>Recent developments</h3><span className="small faint">projects and contracts with page-verified sources</span></div>
          <Async state={companies} rows={4}>{(l) => <DevFeed companies={l} />}</Async>
        </div>

        <div className="panel span-8">
          <div className="cardhead"><h3>Industry overview</h3><Link className="small" to="/map">Industry map</Link></div>
          <Async state={companies} rows={4}>
            {(l) => {
              const by = new Map<string, Company[]>();
              l.forEach((c) => by.set(c.framework, [...(by.get(c.framework) ?? []), c]));
              const groups = [...by.entries()].sort((a, b) => b[1].length - a[1].length);
              return (
                <div className="indrows">
                  {groups.map(([f, cs]) => (
                    <div key={f} className="indrow">
                      <FrameworkIcon framework={f} />
                      <span className="nm">{frameworkLabel(f)}</span>
                      <span className="ct">{cs.length}</span>
                      <div className="tk-line" title={cs.map((c) => c.ticker).join(", ")}>{cs.map((c) => <Link key={c.ticker} to={`/company/${c.ticker}`}>{c.ticker}</Link>)}</div>
                    </div>
                  ))}
                </div>
              );
            }}
          </Async>
        </div>

        <div className="panel span-4">
          <div className="cardhead"><h3>Upcoming company events</h3><span className="small faint">dividends, meetings, share issues · official notices</span></div>
          <UpcomingEvents />
          <div className="small faint" style={{ marginTop: 12 }}>Market prices: not available, no licensed source.</div>
        </div>
      </div>
    </>
  );
}

interface CalEvent { event_id: string; ticker: string; event_date: string; date_status: string; title: string }

function UpcomingEvents() {
  const state = useApi<CalEvent[]>("/calendar");
  const today = new Date().toISOString().slice(0, 10);
  return (
    <Async state={state} rows={3}>
      {(d) => {
        const next = (d ?? []).filter((e) => e.event_date >= today).slice(0, 4);
        if (next.length === 0) return <div className="empty">No upcoming event recorded. The calendar is filled by hand from official notices, so it is incomplete.</div>;
        return (
          <div className="stack" style={{ gap: 0 }}>
            {next.map((e) => (
              <Link key={e.event_id} to={`/company/${e.ticker}?tab=news`} style={{ color: "inherit", textDecoration: "none", padding: "10px 0", borderBottom: "1px solid var(--bd)" }}>
                <div style={{ fontWeight: 500, lineHeight: 1.4 }}><b>{e.ticker}</b> · {e.title}</div>
                <div className="small faint" style={{ marginTop: 3 }}>{e.event_date}{e.date_status === "expected" ? " (expected)" : ""}</div>
              </Link>
            ))}
          </div>
        );
      }}
    </Async>
  );
}

function DevFeed({ companies }: { companies: Company[] }) {
  const paths = useMemo(() => companies.map((c) => `/companies/${c.ticker}/developments`), [companies]);
  const loaded = useMany<any[]>(paths, 8);
  const items: Dev[] = useMemo(
    () =>
      companies
        .flatMap((c) => ((loaded.data[`/companies/${c.ticker}/developments`]?.data as any[]) ?? []).map((d) => ({ ...d, ticker: c.ticker }) as Dev))
        .filter((d) => d.current_status?.effective_date)
        .sort((a, b) => String(b.current_status!.effective_date).localeCompare(String(a.current_status!.effective_date)))
        .slice(0, 6),
    [companies, loaded.data],
  );
  if (loaded.done < companies.length) return <div className="small muted">Loading developments… {loaded.done} / {companies.length}</div>;
  return (
    <div className="stack stagger" style={{ gap: 0 }}>
      {items.map((d, i) => (
        <Link key={d.development_id} to={`/company/${d.ticker}`} style={{ color: "inherit", textDecoration: "none", ["--i" as string]: i }}>
          <div className="row" style={{ flexWrap: "nowrap", gap: 14, padding: "11px 0", borderBottom: "1px solid var(--bd)" }}>
            <b className="tk" style={{ width: 52, flex: "none" }}>{d.ticker}</b>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 500, fontSize: 14.5 }}>{d.en?.name ?? d.name}</div>
              <div className="small faint">{d.en?.location ?? d.location ?? ""}{d.location ? " · " : ""}status as of {d.current_status!.effective_date}</div>
            </div>
            <StatusChip value="OK" label={d.current_status!.status.replace(/_/g, " ")} />
          </div>
        </Link>
      ))}
      {items.length === 0 && <div className="empty">No dated developments found.</div>}
    </div>
  );
}
