import { useState } from "react";
import { useApi } from "../../api";
import { Async, SignalMark, StatusChip } from "../../ui";
import { fmtBn, fmtInt, fmtMult, fmtPct, fmtScore } from "../../format";
import AnalysisSections from "./AnalysisSections";

interface Finding {
  id: string;
  rule: string;
  topic: string;
  signal: string;
  text: string;
  inputs: { section: string; year: number; metric: string; value: number }[];
  dimensions?: string[];
}
interface Fact { id: string; metric: string; label: string; label_en?: string; year: number | null; value: number; format: string; display: string }
const SYNTHESIS = new Set(["strengths", "weaknesses", "risks"]);
interface Dimension {
  status: string;
  findings: string[];
  ai_items: string[];
  ai_items_held_back: number;
}
interface Analysis {
  dimensions: Record<string, Dimension>;
  fact_sheet: {
    facts: Record<string, Fact>;
    findings: Record<string, Finding>;
    findings_en?: Record<string, string>;
    gaps: Record<string, { id: string; text: string }>;
  };
  limitations: string[];
  limitations_en?: string[];
  reviewed_items: { item_id: string; dimension: string; kind: string; statement: string; evidence_ids: string[] }[];
  sections?: Parameters<typeof AnalysisSections>[0]["data"];
}

const TITLES: Record<string, string> = {
  growth: "Growth",
  trends: "Multi-year trends",
  profitability: "Profitability",
  liquidity_leverage: "Liquidity and leverage",
  cash_flow_quality: "Cash flow",
  earnings_quality: "Earnings quality",
  capital_efficiency: "Capital efficiency",
  strengths: "Strengths",
  weaknesses: "Weaknesses",
  risks: "Risks",
};

// Fact value -> English display (the fact's own `display` is Vietnamese-formatted).
function fmtFact(f: Fact): string {
  if (f.format === "amount") return `${fmtBn(f.value)} bn`;
  if (f.format === "growth") return `${f.value > 0 ? "+" : ""}${fmtPct(f.value)}`;
  if (f.format === "pct") return fmtPct(f.value);
  if (f.format === "times") return fmtMult(f.value);
  if (f.format === "int") return fmtInt(f.value);
  return fmtScore(f.value);
}

// Year-by-year table of every fact-sheet metric the topic's findings use; the prose goes below it.
function YearTable({ facts, metrics }: { facts: Fact[]; metrics: Set<string> }) {
  const used = facts.filter((f) => f.year !== null && metrics.has(f.metric));
  if (!used.length) return null;
  const years = [...new Set(used.map((f) => f.year as number))].sort();
  const rows = [...new Set(used.map((f) => f.metric))];
  return (
    <div style={{ overflowX: "auto", margin: "6px 0 10px" }}>
      <table className="t" style={{ width: "auto", minWidth: "60%" }}>
        <thead><tr><th>Metric</th>{years.map((y) => <th key={y} className="r">{y}</th>)}</tr></thead>
        <tbody>
          {rows.map((m) => {
            const cells = used.filter((f) => f.metric === m);
            return (
              <tr key={m}>
                <td>{cells[0].label_en || cells[0].label}</td>
                {years.map((y) => { const c = cells.find((f) => f.year === y); return <td key={y} className="r num">{c ? fmtFact(c) : "—"}</td>; })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// First sentence only: summaries point back to the full paragraph under its own topic.
const firstSentence = (t: string) => t.match(/^.*?[.;](?=\s|$)/)?.[0].replace(/;$/, ".") ?? t;

// Keyboard and mouse: a paragraph that opens the rule's inputs.
const clickable = (open: () => void) => ({
  role: "button", tabIndex: 0, onClick: open,
  onKeyDown: (e: React.KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } },
});

export default function Analyst({ ticker }: { ticker: string }) {
  const state = useApi<Analysis>(`/companies/${ticker}/analysis`);
  const [pick, setPick] = useState<Finding | null>(null);

  return (
    <Async state={state} rows={8}>
      {(d, env) => {
        if (!d) return <div className="callout"><StatusChip value={env.status} /> {env.notes.join(" ")}</div>;
        const meta = env.meta;
        const facts = Object.values(d.fact_sheet.facts);
        const text = (f: Finding) => d.fact_sheet.findings_en?.[f.id] || f.text;
        // A rule serves several topics (RULE_DIMENSIONS); it is written out under its primary topic (its first one) only.
        // Strengths / weaknesses / risks are summaries and list their own findings. Elsewhere a one-line reference.
        const primaryOf = (id: string, key: string) => SYNTHESIS.has(key) ? key : (d.fact_sheet.findings[id]?.dimensions?.[0] ?? key);
        return (
          <>
            <p className="small muted" style={{ margin: "0 0 12px" }}>
              Rule-based findings from the annual statements · click a paragraph to see the figures it uses.
              {meta.generated_at && meta.freshness && !meta.freshness.fact_sheet_current && <span className="faint"> Written on older data ({meta.generated_at.slice(0, 10)}).</span>}
            </p>

            <section className="card">
              <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}><h3 style={{ margin: 0 }}>Financial analysis</h3></div>
              {Object.entries(d.dimensions).map(([key, dim]) => (
                <div key={key} className="prose-topic">
                  <div className="head">
                    <strong>{TITLES[key] ?? key}</strong>
                    {dim.status === "not_evaluable" && <StatusChip value="NOT_EVALUABLE" label="not evaluable" />}
                    {dim.status === "not_applicable" && <StatusChip value="NOT_APPLICABLE" label="not applicable" />}
                  </div>
                  {dim.findings.length === 0 && <p className="para small faint">No rule-based finding.</p>}
                  {!SYNTHESIS.has(key) && (
                    <YearTable facts={facts} metrics={new Set(dim.findings.filter((id) => primaryOf(id, key) === key)
                      .flatMap((id) => d.fact_sheet.findings[id]?.inputs.map((x) => x.metric) ?? []))} />
                  )}
                  {dim.findings.map((id) => {
                    const f = d.fact_sheet.findings[id];
                    if (!f) return null;
                    const home = primaryOf(id, key);
                    if (home !== key) return null;                                  // written out once, under its primary topic
                    const own = SYNTHESIS.has(key) && f.dimensions?.[0] !== key ? f.dimensions?.[0] : undefined;   // summary: one line + where the full text is
                    return (
                      <p key={id} className="para link" title="Show the figures this rule used" {...clickable(() => setPick(f))}>
                        <SignalMark signal={f.signal} /> {own ? firstSentence(text(f)) : text(f)}
                        {own && TITLES[own] && <span className="micro faint"> (see {TITLES[own]})</span>} <span className="micro faint">{id}</span>
                      </p>
                    );
                  })}
                  {d.reviewed_items.filter((x) => x.dimension === key).map((x) => (
                    <p key={x.item_id} className="para">
                      <StatusChip value="AI" label="AI · reviewed" /> {x.statement} <span className="micro faint">{x.evidence_ids.join(", ")}</span>
                    </p>
                  ))}
                </div>
              ))}
              <p className="para micro faint" style={{ marginTop: 12 }}>
                Thresholds are rules of thumb, not industry standards. AI-written commentary is shown only after a person reviews it.
              </p>
            </section>
            {d.sections && <AnalysisSections data={d.sections} />}

            {pick && (
              <>
                <div className="overlay" style={{ background: "rgba(0,0,0,.35)", zIndex: 80 }} onMouseDown={() => setPick(null)} />
                <aside className="drawer" role="dialog" aria-label="Evidence">
                  <div className="row" style={{ justifyContent: "space-between" }}><span className="eyebrow">Evidence · {pick.id}</span><button className="btn" onClick={() => setPick(null)} aria-label="Close">✕</button></div>
                  <p style={{ margin: "16px 0", lineHeight: 1.7 }}>{text(pick)}</p>
                  <h4 style={{ marginBottom: 8 }}>Inputs the rule used</h4>
                  <table className="t">
                    <thead><tr><th>Metric</th><th>Year</th><th className="r">Stored value</th></tr></thead>
                    <tbody>
                      {pick.inputs.map((x, i) => <tr key={i}><td>{x.metric.replace(/_/g, " ")}</td><td>{x.year}</td><td className="r num">{x.value}</td></tr>)}
                    </tbody>
                  </table>
                  <div className="small faint" style={{ marginTop: 12 }}>Raw values as stored (ratios as decimals, amounts in VND). Computed by the backend rule “{pick.rule}”.</div>
                </aside>
              </>
            )}
          </>
        );
      }}
    </Async>
  );
}
