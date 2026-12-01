import { useState } from "react";
import { useApi } from "../../api";
import { Async, Notes, SignalMark, StatusChip } from "../../ui";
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
    facts: Record<string, { id: string; label: string; label_en?: string; year: number | null; display: string }>;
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
        const text = (f: Finding) => d.fact_sheet.findings_en?.[f.id] || f.text;
        // A rule serves several topics (RULE_DIMENSIONS); it is written out under its primary topic (its first one) only.
        // Strengths / weaknesses / risks are summaries and list their own findings. Elsewhere a one-line reference.
        const primaryOf = (id: string, key: string) => SYNTHESIS.has(key) ? key : (d.fact_sheet.findings[id]?.dimensions?.[0] ?? key);
        return (
          <>
            <p className="small muted" style={{ margin: "0 0 12px" }}>
              Rule-based findings from the stored statements · click a paragraph to see the figures it uses · not investment advice.{" "}
              {meta.generated_at && <span className="faint">
                Generated {meta.generated_at.slice(0, 10)} · validator {meta.validator} ·{" "}
                {meta.freshness?.fact_sheet_current ? "matches current data" : "differs from current data"}
                {meta.freshness?.inputs_not_in_fact_sheet?.length ? ` · not yet seen: ${meta.freshness.inputs_not_in_fact_sheet.join(", ")}` : ""}
              </span>}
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
                  {dim.findings.map((id) => {
                    const f = d.fact_sheet.findings[id];
                    if (!f) return null;
                    const home = primaryOf(id, key);
                    if (home !== key) return (
                      <p key={id} className="para link small muted" title="Show the figures this rule used" {...clickable(() => setPick(f))}>
                        <SignalMark signal={f.signal} /> Also relevant here: {id}, explained under “{TITLES[home] ?? home}”.
                      </p>
                    );
                    return (
                      <p key={id} className="para link" title="Show the figures this rule used" {...clickable(() => setPick(f))}>
                        <SignalMark signal={f.signal} /> {text(f)} <span className="micro faint">{id}</span>
                      </p>
                    );
                  })}
                  {d.reviewed_items.filter((x) => x.dimension === key).map((x) => (
                    <p key={x.item_id} className="para">
                      <StatusChip value="AI" label="AI · reviewed" /> {x.statement} <span className="micro faint">{x.evidence_ids.join(", ")}</span>
                    </p>
                  ))}
                  {dim.ai_items_held_back > 0 && <p className="para micro faint">{dim.ai_items_held_back} AI comment(s) held back until reviewed.</p>}
                </div>
              ))}
              <div className="prose-topic">
                <div className="head"><strong>Limitations</strong></div>
                {(d.limitations_en ?? d.limitations).map((l, i) => <p key={i} className="para small muted">{l}</p>)}
              </div>
            </section>
            <Notes notes={env.notes} />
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
