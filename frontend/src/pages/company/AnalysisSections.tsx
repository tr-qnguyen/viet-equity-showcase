import { useState } from "react";
import { StatusChip } from "../../ui";

// Shape of data.sections from /companies/{ticker}/analysis (company_analysis.py, deterministic, no model).
type Source = Record<string, unknown> & { type: string; tier: string; name?: string; title?: string; url?: string; page?: number; period?: string | number;
  excerpt?: string; publication_date?: string; verification?: string; statement_type?: string; claim_vi?: string; label?: string; value?: string };
interface Item { text: string; evidence: string[]; kind?: string; severity?: string; basis?: string }
type Group = { title: string; status: string; note: string; items: Item[] };
interface Series { metric: string; label: string; format?: string; pattern: string; cagr?: number | null; text: string; evidence: string[]; anomalies?: { text: string }[] }
interface Sections {
  signature: string;
  sources: Record<string, Source>;
  sections: {
    risks: { status: string; severity_rule: string; limitations: string[]; categories: Record<string, Group> };
    trends: { status: string; limitations: string[]; series: Series[] };
    competitive_position: { status: string; note: string; limitations: string[]; dimensions: Record<string, Group> };
    business: { status: string; missing: string[]; limitations: string[]; business_model: Item | null; products_services: Item[]; revenue_drivers: Item[]; cost_drivers: Item[];
      segments: Item[]; links_to_financials: Item[]; growth_drivers: Item[]; structural_weaknesses: Item[] };
    peer_context: { status: string; reason: string | null; members: string[]; basis: string; items: Item[] };
  };
}

// Status words -> chip colour (format.chipFor): green = checked, yellow = partial / claimed, orange = observed risk, grey = not evaluable.
const CHIP: Record<string, string> = { COMPLETE: "OK", NO_SIGNAL: "OK", PARTIAL: "PARTIAL", POTENTIAL_ONLY: "PARTIAL", EVIDENCE_COMPANY_CLAIMED: "PARTIAL",
  QUANTITATIVE_SIGNAL_ONLY: "PARTIAL", OBSERVED: "WARNING", NOT_EVALUABLE: "UNKNOWN" };
const LABEL: Record<string, string> = { COMPLETE: "complete", PARTIAL: "partial", NO_SIGNAL: "no signal", POTENTIAL_ONLY: "potential only", OBSERVED: "observed",
  NOT_EVALUABLE: "not evaluable", EVIDENCE_COMPANY_CLAIMED: "company claim", QUANTITATIVE_SIGNAL_ONLY: "peer numbers only" };
const Chip = ({ s }: { s: string }) => <StatusChip value={CHIP[s] ?? s} label={LABEL[s] ?? s.toLowerCase()} />;

function Refs({ ids, open }: { ids: string[]; open: (id: string) => void }) {
  return <>{ids.map((id) => <button key={id} className="btn micro ref" onClick={() => open(id)} title="Show the source">{id}</button>)}</>;
}

function Para({ item, open }: { item: Item; open: (id: string) => void }) {
  // Only the severity of a risk seen in the figures; the long status vocabulary stays in the API, not on screen.
  const tag = item.kind === "observed" ? item.severity : item.kind === "potential" ? "possible" : null;
  const colour = tag === "high" ? "var(--dn)" : tag === "medium" ? "var(--ref)" : undefined;   // theme colours (contrast-tested)
  return <p className="para small">{tag && <span className={colour ? "micro tag" : "micro faint tag"} style={colour ? { color: colour, fontWeight: 600 } : undefined}>{tag}</span>}{item.text}<Refs ids={item.evidence} open={open} /></p>;
}

// Short trend words for the table; the backend's full sentence stays in the API.
const TREND: Record<string, string> = { stable: "Flat", consistent_increase: "▲ Rising every year", consistent_decrease: "▼ Falling every year",
  increase_with_flat_year: "▲ Rising (one flat year)", decrease_with_flat_year: "▼ Falling (one flat year)", recovery_up: "▲ Recovering",
  recovery_down: "▼ Rose, then fell", volatile: "Volatile", reversal_down: "▼ Turned down in latest year", reversal_up: "▲ Turned up in latest year",
  mixed: "No clear direction", sign_change: "Negative / zero year", insufficient_history: "Too few years" };

function TrendTable({ series, sources, open }: { series: Series[]; sources: Record<string, Source>; open: (id: string) => void }) {
  const cell = (id: string) => sources[id];
  const years = [...new Set(series.flatMap((t) => t.evidence.map((id) => Number(cell(id)?.period)).filter(Boolean)))].sort();
  const notes = series.flatMap((t) => (t.anomalies ?? []).map((a) => `${t.label}: ${a.text}`));
  return (
    <>
      <div style={{ overflowX: "auto" }}>
        <table className="t">
          <thead><tr><th>Metric</th>{years.map((y) => <th key={y} className="r">{y}</th>)}<th className="r">Avg growth / yr</th><th>Trend</th></tr></thead>
          <tbody>
            {series.map((t) => (
              <tr key={t.metric}>
                <td>{t.label}</td>
                {years.map((y) => {
                  const id = t.evidence.find((e) => Number(cell(e)?.period) === y);
                  const v = id ? String(cell(id)?.value ?? "").replace(/^VND /, "") : "";
                  return <td key={y} className="r num">{id ? <button className="btn-link num" title={`Source ${id}`} onClick={() => open(id)}>{v}</button> : "—"}</td>;
                })}
                <td className="r num">{typeof t.cagr === "number" ? `${t.cagr > 0 ? "+" : ""}${(t.cagr * 100).toFixed(1)}%` : "—"}</td>
                <td className="small">{TREND[t.pattern] ?? t.pattern}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {notes.map((n, i) => <p key={i} className="para small">{n}</p>)}
      <p className="micro faint" style={{ marginTop: 6 }}>Amounts in VND bn. A 3-4 year series is too short to call a trend durable. Click a value to see its source.</p>
    </>
  );
}

// Risks as one table: a row per finding; categories with nothing to show collapse into one line.
function RiskTable({ groups, open }: { groups: Record<string, Group>; open: (id: string) => void }) {
  const rows = Object.values(groups).flatMap((g) => g.items.map((x) => ({ g, x })));
  const quiet = Object.values(groups).filter((g) => !g.items.length).map((g) => g.title);
  const level = (x: Item) => x.kind === "observed" ? x.severity ?? "" : "possible";
  const colour = (l: string) => l === "high" ? "var(--dn)" : l === "medium" ? "var(--ref)" : undefined;
  return (
    <>
      <table className="t">
        <thead><tr><th>Area</th><th>Level</th><th>What was found</th><th>Source</th></tr></thead>
        <tbody>
          {rows.map(({ g, x }, i) => (
            <tr key={i}>
              <td className="small">{g.title}</td>
              <td className="small" style={{ color: colour(level(x)), fontWeight: colour(level(x)) ? 600 : undefined }}>{level(x)}</td>
              <td className="small">{x.text.replace(/^The company discloses a risk: /, "")}</td>
              <td><Refs ids={x.evidence} open={open} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      {quiet.length > 0 && <p className="para small faint" style={{ marginTop: 8 }}>No warning sign: {quiet.join(", ")}.</p>}
      <p className="micro faint">Low / medium / high = a warning seen in the figures; possible = a risk the company itself discloses in its report.</p>
    </>
  );
}

function Block({ title, children }: { title: string; status?: string; children: React.ReactNode }) {
  return (
    <section className="card" style={{ marginTop: 16 }}>
      <h3 style={{ margin: "0 0 8px" }}>{title}</h3>
      {children}
    </section>
  );
}

const List = ({ items, open, empty }: { items: Item[]; open: (id: string) => void; empty?: string }) =>
  items.length ? <>{items.map((x, i) => <Para key={i} item={x} open={open} />)}</> : <p className="para small faint">{empty ?? "No verified source."}</p>;


function Topic({ title, status, children }: { title: string; status?: string; children: React.ReactNode }) {
  return <div className="prose-topic"><div className="head"><strong className="small">{title}</strong>{status && <Chip s={status} />}</div>{children}</div>;
}

function Groups({ groups, open }: { groups: Record<string, Group>; open: (id: string) => void }) {
  return <>{Object.entries(groups).map(([key, g]) => (
    <Topic key={key} title={g.title}>{g.items.length ? <List items={g.items} open={open} /> : <p className="para small faint">{g.status === "NO_SIGNAL" ? "No warning sign in the figures." : g.note}</p>}</Topic>
  ))}</>;
}

// Human-readable rows of a source entry, in a fixed order.
const FIELDS: [string, string][] = [["label", "Metric"], ["value", "Stored value"], ["name", "Source"], ["title", "Document"], ["file", "File"], ["page", "Page"],
  ["period", "Period"], ["publication_date", "Published"], ["url", "Link"], ["url_kind", "Link type"], ["verification", "Verification"],
  ["statement_type", "Kind of statement"], ["tier", "Source tier"], ["location", "Location"], ["rule", "Rule"], ["median", "Median"], ["status", "Status"], ["sha256", "SHA-256"]];

function SourceView({ src }: { src: Source }) {
  const rows = FIELDS.filter(([k]) => src[k] !== null && src[k] !== undefined && src[k] !== "");
  return (
    <>
      {src.excerpt && src.type !== "provider_data" && (
        <blockquote className="small" style={{ margin: "14px 0", padding: "10px 14px", borderLeft: "3px solid var(--ac)", background: "var(--s2)", lineHeight: 1.7 }}>
          “{src.excerpt}”<div className="micro faint" style={{ marginTop: 6 }}>Verbatim quote from the source document (original language).</div>
        </blockquote>
      )}
      <table className="t" style={{ marginTop: 12 }}>
        <tbody>
          {rows.map(([k, label]) => {
            const v = src[k];
            return (
              <tr key={k}><th style={{ width: "32%" }}>{label}</th>
                <td className="small" style={{ lineHeight: 1.6, wordBreak: "break-word" }}>
                  {k === "url" && typeof v === "string" ? <a href={v} target="_blank" rel="noreferrer noopener">{v}</a> : typeof v === "object" ? JSON.stringify(v) : String(v)}
                </td></tr>
            );
          })}
          {src.type === "derived_rule" && Array.isArray(src.inputs) && (
            <tr><th>Inputs</th><td className="small">{(src.inputs as { metric: string; year: number; value: number }[]).map((x, i) => <div key={i}>{x.metric.replace(/_/g, " ")} {x.year}: {x.value}</div>)}</td></tr>
          )}
          {src.type === "peer_median" && src.members ? (
            <tr><th>Peers</th><td className="small">{Object.entries(src.members as Record<string, number>).map(([t, v]) => <div key={t}>{t}: {v}</div>)}</td></tr>
          ) : null}
        </tbody>
      </table>
    </>
  );
}

export default function AnalysisSections({ data }: { data: Sections }) {
  const [pick, setPick] = useState<string | null>(null);
  const s = data.sections;
  const open = (id: string) => setPick(id);
  const src = pick ? data.sources[pick] : null;
  const b = s.business;
  return (
    <>
      <Block title="Risk analysis" status={s.risks.status}>
        <RiskTable groups={s.risks.categories} open={open} />
      </Block>

      <Block title="Multi-year trends" status={s.trends.status}>
        <TrendTable series={s.trends.series} sources={data.sources} open={open} />
      </Block>

      <Block title="Competitive position" status={s.competitive_position.status}>
        <div className="callout small" style={{ marginBottom: 8 }}>{s.competitive_position.note}</div>
        <Groups groups={s.competitive_position.dimensions} open={open} />
      </Block>

      <Block title="Business analysis" status={b.status}>
        <Topic title="Business model">{b.business_model ? <List items={[b.business_model]} open={open} /> : <p className="para small faint">No verified source.</p>}</Topic>
        <Topic title="Products and services"><List items={b.products_services} open={open} /></Topic>
        <Topic title="Revenue drivers"><List items={b.revenue_drivers} open={open} /></Topic>
        <Topic title="Cost drivers"><List items={b.cost_drivers} open={open} /></Topic>
        <Topic title="Segments (verified tables)"><List items={b.segments} open={open} empty="No verified segment table." /></Topic>
        <Topic title="Developments and same-year financials"><List items={b.links_to_financials} open={open} empty="No development with a same-year figure." /></Topic>
        <Topic title="Announced growth drivers (not yet realised)"><List items={b.growth_drivers} open={open} empty="None recorded." /></Topic>
        <Topic title="Structural weaknesses (rule findings)"><List items={b.structural_weaknesses} open={open} empty="No negative rule finding on growth, margins or returns." /></Topic>
      </Block>

      <Block title="Peer context" status={s.peer_context.status}>
        <List items={s.peer_context.items} open={open} empty={s.peer_context.reason ?? "Not evaluable."} />
      </Block>
      <div className="micro faint" style={{ marginTop: 8 }}>Fixed rules on the annual statements: the same data always gives the same text. Share prices and news are not covered. Not investment advice.</div>

      {pick && (
        <>
          <div className="overlay" style={{ background: "rgba(0,0,0,.35)", zIndex: 80 }} onMouseDown={() => setPick(null)} />
          <aside className="drawer" role="dialog" aria-label="Source">
            <div className="row" style={{ justifyContent: "space-between" }}><span className="eyebrow">Source · {pick}</span><button className="btn" onClick={() => setPick(null)} aria-label="Close">✕</button></div>
            {!src ? <p className="small">Source entry missing.</p> : <SourceView src={src} />}
          </aside>
        </>
      )}
    </>
  );
}
