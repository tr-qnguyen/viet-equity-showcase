import { useMemo, useState } from "react";
import { useApi } from "../../api";
import { fmtBn } from "../../format";
import { Async, Notes, Sparkline, StatusChip } from "../../ui";

interface Line {
  statement: string;
  fiscal_year: number;
  fiscal_period: string;
  item_id: string;
  label_vi: string | null;
  label_en: string | null;
  value: number | null;
  scope: string;
  verification?: string;
  period_type?: string;
  basis?: string;
  audit_status?: string;
  source?: string;
  source_url?: string;
}

const STATEMENTS = [
  { id: "income_statement", label: "Income statement" },
  { id: "balance_sheet", label: "Balance sheet" },
  { id: "cash_flow", label: "Cash flow" },
];

export default function Financials({ ticker }: { ticker: string }) {
  const [statement, setStatement] = useState("income_statement");
  const [kind, setKind] = useState<"annual" | "interim">("annual");
  const state = useApi<Line[]>(`/companies/${ticker}/financials?kind=${kind}&statement=${statement}&limit=1000`);

  return (
    <div className="card">
      <div className="toolbar">
        <div className="seg" role="group" aria-label="Statement">
          {STATEMENTS.map((s) => (
            <button key={s.id} className={statement === s.id ? "active" : ""} onClick={() => setStatement(s.id)}>{s.label}</button>
          ))}
        </div>
        <div className="seg" role="group" aria-label="Period type">
          <button className={kind === "annual" ? "active" : ""} onClick={() => setKind("annual")}>Annual</button>
          <button className={kind === "interim" ? "active" : ""} onClick={() => setKind("interim")}>Interim</button>
        </div>
        <span className="small faint">VND billions (stored VND ÷ 10⁹)</span>
      </div>
      <Async state={state} rows={10}>
        {(lines, env) => <Table lines={lines} status={env.status} notes={env.notes} reconciliation={env.meta.reconciliation} kind={kind} />}
      </Async>
    </div>
  );
}

function Table({ lines, status, notes, reconciliation, kind }: { lines: Line[]; status: string; notes: string[]; reconciliation?: any[]; kind: string }) {
  const model = useMemo(() => {
    const colKey = (l: Line) => (l.fiscal_period === "FY" ? `${l.fiscal_year}` : `${l.fiscal_year} ${l.fiscal_period}`);
    const cols = [...new Set(lines.map(colKey))].sort();
    const rows = new Map<string, { label: string; cells: Map<string, number | null> }>();
    lines.forEach((l) => {
      const r = rows.get(l.item_id) ?? { label: l.label_en || l.label_vi || l.item_id, cells: new Map() };
      r.cells.set(colKey(l), l.value);
      rows.set(l.item_id, r);
    });
    // Scope and verification differ per year (e.g. FY2025 verified, older years not): each chip names the columns it covers.
    const byValue = (pick: (l: Line) => string | null | undefined) => {
      const m = new Map<string, Set<string>>();
      lines.forEach((l) => { const v = pick(l); if (v) m.set(v, (m.get(v) ?? new Set()).add(colKey(l))); });
      return [...m.entries()].map(([value, set]) => ({ value, cols: [...set].sort().join(", ") }));
    };
    const scopes = byValue((l) => l.scope);
    const verifs = byValue((l) => l.verification);
    const bases = [...new Set(lines.map((l) => l.basis).filter(Boolean))] as string[];
    return { cols, rows: [...rows.entries()], scopes, verifs, bases };
  }, [lines]);

  if (lines.length === 0) {
    return (
      <div className="empty">
        <StatusChip value={status} />
        <div style={{ marginTop: 10 }}>No {kind} statement lines stored for this selection.</div>
        <Notes notes={notes} />
      </div>
    );
  }
  return (
    <>
      <div className="row" style={{ marginBottom: 14 }}>
        {model.scopes.map((s) => <span key={s.value} className="row"><span className="small faint">Scope {s.cols}</span><StatusChip value={s.value} /></span>)}
        {model.verifs.map((v) => <span key={v.value} className="row"><StatusChip value={v.value} /><span className="small faint">{v.cols}</span></span>)}
        {model.bases.map((b) => <span key={b} className="chip c-off">{b.replace(/_/g, " ")}</span>)}
      </div>
      {reconciliation && reconciliation.length > 0 && (
        <div className="callout warn" style={{ marginBottom: 14 }}>
          <b>Known mismatch against audited statements</b>
          {reconciliation.map((r, i) => <div key={i} className="small" style={{ marginTop: 6 }}>{typeof r === "string" ? r : JSON.stringify(r)}</div>)}
        </div>
      )}
      <div className="tablewrap">
        <table className="t">
          <thead>
            <tr>
              <th className="first">Line item</th>
              {model.cols.map((c) => <th key={c} className="r">{c}</th>)}
              <th className="r">Trend</th>
            </tr>
          </thead>
          <tbody>
            {model.rows.map(([id, r]) => {
              const vals = model.cols.map((c) => r.cells.get(c) ?? null);
              return (
                <tr key={id}>
                  <td className="first">{r.label}</td>
                  {vals.map((v, i) => <td key={i} className="r num">{fmtBn(v)}</td>)}
                  <td className="r"><Sparkline values={vals} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <Notes notes={notes} />
    </>
  );
}
