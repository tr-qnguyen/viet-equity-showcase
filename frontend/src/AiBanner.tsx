import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useApi, type Company } from "./api";

interface Finding {
  id: string;
  rule: string;
  signal: string;
  text: string;
}
interface Analysis {
  fact_sheet: { findings: Record<string, Finding>; findings_en?: Record<string, string> };
}

const SIGNAL: Record<string, string> = { positive: "c-ok", negative: "c-bad", neutral: "c-off", mixed: "c-warn" };

/** The AI feature, up front. The sentences shown are the stored rule-based findings of the draft analysis, never typed by hand. */
export default function AiBanner({ companies, ticker, onTicker }: { companies: Company[]; ticker: string; onTicker: (t: string) => void }) {
  const state = useApi<Analysis>(`/companies/${ticker}/analysis`);
  const findings = useMemo(() => Object.values(state.env?.data?.fact_sheet?.findings ?? {}).filter((f) => f.signal !== "neutral" || f.rule === "growth_mix"), [state.env]);
  const [i, setI] = useState(0);
  useEffect(() => setI(0), [ticker]);
  useEffect(() => {
    if (findings.length < 2 || document.documentElement.dataset.motion === "reduced") return;
    const t = window.setInterval(() => setI((x) => (x + 1) % findings.length), 7000);
    return () => window.clearInterval(t);
  }, [findings.length]);
  const f = findings[i];

  return (
    <div className="aibanner">
      <div className="ai-left">
        <h2>Stock analysis</h2>
        <p className="muted">Growth, margins, leverage, cash flow and earnings quality, explained by fixed rules straight from the stored statements. Every sentence names the numbers it uses, so you can check it.</p>
        <div className="row" style={{ marginTop: 14 }}>
          <select className="input" value={ticker} onChange={(e) => onTicker(e.target.value)} aria-label="Company for stock analysis">
            {companies.map((c) => <option key={c.ticker} value={c.ticker}>{c.ticker} · {c.name}</option>)}
          </select>
          <Link className="btn primary" to={`/company/${ticker}?tab=analysis`}>Open stock analysis</Link>
        </div>
      </div>
      <div className="ai-right" aria-live="polite">
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
          <span className="row" style={{ gap: 8 }}><b className="tk">{ticker}</b>{f && <span className={`chip ${SIGNAL[f.signal] ?? "c-off"}`}>{f.signal}</span>}</span>
          <span className="chip c-ok">Rule-based · traced to stored figures</span>
        </div>
        {state.loading && <div className="small muted">Reading the analysis…</div>}
        {state.error && <div className="small err">Analysis not available.</div>}
        {!state.loading && !f && !state.error && <div className="small muted">No analysis stored for this company yet.</div>}
        {f && <p key={`${ticker}-${f.id}`} className="ai-text">{state.env?.data?.fact_sheet?.findings_en?.[f.id] || f.text}</p>}
        <div className="row small faint" style={{ justifyContent: "space-between", marginTop: 10 }}>
          <span>{f ? `${f.id} · rule: ${f.rule.replace(/_/g, " ")}` : ""}</span>
          <span className="dots" aria-hidden="true">{findings.slice(0, 8).map((x, k) => <i key={x.id} className={k === i % 8 ? "on" : ""} />)}</span>
        </div>
        <div className="small faint" style={{ marginTop: 8 }}>AI-written commentary is kept out until a person reviews it.</div>
      </div>
    </div>
  );
}
