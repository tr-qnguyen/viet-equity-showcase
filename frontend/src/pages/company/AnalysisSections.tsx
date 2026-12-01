import { useState } from "react";
import { StatusChip } from "../../ui";

// Shape of data.sections from /companies/{ticker}/analysis (company_analysis.py, deterministic, no model).
type Source = Record<string, unknown> & { type: string; tier: string; name?: string; title?: string; url?: string; page?: number; period?: string | number;
  excerpt?: string; publication_date?: string; verification?: string; statement_type?: string; claim_vi?: string; label?: string; value?: string };
interface Item { text: string; evidence: string[]; kind?: string; severity?: string; basis?: string }
type Group = { title: string; status: string; note: string; items: Item[] };
interface Sections {
  signature: string;
  sources: Record<string, Source>;
  sections: {
    risks: { status: string; severity_rule: string; limitations: string[]; categories: Record<string, Group> };
    trends: { status: string; limitations: string[]; series: { metric: string; label: string; pattern: string; text: string; evidence: string[] }[] };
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
  const tag = item.kind === "observed" ? `observed · ${item.severity}` : item.kind === "potential" ? "potential · not rated" : item.kind?.replace(/_/g, " ");
  return <p className="para small">{tag && <span className="micro faint tag">{tag}</span>}{item.text}<Refs ids={item.evidence} open={open} /></p>;
}

function Block({ title, status, children }: { title: string; status: string; children: React.ReactNode }) {
  return (
    <section className="card" style={{ marginTop: 16 }}>
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}><h3 style={{ margin: 0 }}>{title}</h3><Chip s={status} /></div>
      {children}
    </section>
  );
}

const List = ({ items, open, empty }: { items: Item[]; open: (id: string) => void; empty?: string }) =>
  items.length ? <>{items.map((x, i) => <Para key={i} item={x} open={open} />)}</> : <p className="para small faint">{empty ?? "No verified source."}</p>;

const Limits = ({ notes }: { notes: string[] }) => <div style={{ marginTop: 10 }}>{notes.map((n, i) => <p key={i} className="para micro faint">{n}</p>)}</div>;

function Topic({ title, status, children }: { title: string; status?: string; children: React.ReactNode }) {
  return <div className="prose-topic"><div className="head"><strong className="small">{title}</strong>{status && <Chip s={status} />}</div>{children}</div>;
}

function Groups({ groups, open }: { groups: Record<string, Group>; open: (id: string) => void }) {
  return <>{Object.entries(groups).map(([key, g]) => (
    <Topic key={key} title={g.title} status={g.status}>{g.items.length ? <List items={g.items} open={open} /> : <p className="para small faint">{g.note}</p>}</Topic>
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
        <p className="para micro faint">{s.risks.severity_rule}</p>
        <Groups groups={s.risks.categories} open={open} />
        <Limits notes={s.risks.limitations} />
      </Block>

      <Block title="Multi-year trends" status={s.trends.status}>
        {s.trends.series.map((t) => <p key={t.metric} className="para small">{t.text}<Refs ids={t.evidence} open={open} /></p>)}
        <Limits notes={s.trends.limitations} />
      </Block>

      <Block title="Competitive position" status={s.competitive_position.status}>
        <div className="callout small" style={{ marginBottom: 8 }}>{s.competitive_position.note}</div>
        <Groups groups={s.competitive_position.dimensions} open={open} />
        <Limits notes={s.competitive_position.limitations} />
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
        <Limits notes={b.limitations} />
      </Block>

      <Block title="Peer context" status={s.peer_context.status}>
        <p className="para micro faint">{s.peer_context.basis}. Confidence LOW.</p>
        <List items={s.peer_context.items} open={open} empty={s.peer_context.reason ?? "Not evaluable."} />
      </Block>
      <div className="micro faint" style={{ marginTop: 8 }}>Deterministic rules, no model: the same data always gives the same text · signature {data.signature.slice(0, 12)} · not investment advice.</div>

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
