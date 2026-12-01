import { useMemo, useState } from "react";
import { useApi, type Metric } from "../../api";
import { DASH, fmtBn, metricLabel } from "../../format";
import { apply, type Op } from "../../formula";

// User-defined rows: A (+ − × ÷) B over stored annual values. Computed in the browser from what the API returns; the
// backend analysis never uses them. Saved in localStorage so the same formula works for every ticker.
interface Line { statement: string; fiscal_year: number; item_id: string; label_vi: string | null; label_en: string | null; value: number | null }
type Fmt = "auto" | "pct" | "times" | "bn";
interface Formula { id: string; name: string; a: string; op: Op; b: string; fmt: Fmt }
type Series = Record<number, number | null>;

const KEY = "ve.formulas";
const OPS: [Op, string][] = [["+", "+"], ["-", "−"], ["*", "×"], ["/", "÷"]];
const STATEMENTS: Record<string, string> = { income_statement: "Income", balance_sheet: "Balance sheet", cash_flow: "Cash flow" };

const load = (): Formula[] => { try { return JSON.parse(localStorage.getItem(KEY) ?? "[]"); } catch { return []; } };
const save = (f: Formula[]) => localStorage.setItem(KEY, JSON.stringify(f));


function show(v: number | null, fmt: Fmt): string {
  if (v === null) return DASH;
  const f = fmt === "auto" ? (Math.abs(v) >= 1e6 ? "bn" : "num") : fmt;
  if (f === "bn") return fmtBn(v);
  if (f === "pct") return `${(v * 100).toLocaleString("vi-VN", { maximumFractionDigits: 2 })}%`;
  if (f === "times") return `${v.toLocaleString("vi-VN", { maximumFractionDigits: 2 })}×`;
  return v.toLocaleString("vi-VN", { maximumFractionDigits: 4 });
}

export default function CustomFormulas({ ticker, metrics, years }: { ticker: string; metrics: Metric[]; years: number[] }) {
  const inc = useApi<Line[]>(`/companies/${ticker}/financials?kind=annual&statement=income_statement&limit=1000`);
  const bal = useApi<Line[]>(`/companies/${ticker}/financials?kind=annual&statement=balance_sheet&limit=1000`);
  const cf = useApi<Line[]>(`/companies/${ticker}/financials?kind=annual&statement=cash_flow&limit=1000`);
  const [formulas, setFormulas] = useState<Formula[]>(load);
  const [draft, setDraft] = useState({ name: "", a: "", op: "/" as Op, b: "", fmt: "auto" as Fmt });

  // operand label -> per-year values; a statement label repeated with different values in one year is ambiguous (null)
  const operands = useMemo(() => {
    const map = new Map<string, Series>();
    const clash = new Set<string>();
    for (const st of [inc, bal, cf]) for (const l of st.env?.data ?? []) {
      const label = `${STATEMENTS[l.statement] ?? l.statement} · ${l.label_en || l.label_vi || l.item_id}`;
      const s = map.get(label) ?? {};
      if (l.fiscal_year in s && s[l.fiscal_year] !== l.value) clash.add(`${label}|${l.fiscal_year}`);
      s[l.fiscal_year] = l.value;
      map.set(label, s);
    }
    clash.forEach((k) => { const [label, y] = k.split("|"); map.get(label)![Number(y)] = null; });
    for (const m of metrics) {
      const s: Series = {};
      for (const [y, c] of Object.entries(m.by_year)) s[Number(y)] = c.value;
      map.set(`Metric · ${metricLabel(m.metric)}`, s);
    }
    for (const f of formulas) {                           // earlier formulas can be operands of later ones
      const s: Series = {};
      for (const y of years) s[y] = apply(value(map, f.a, y), f.op, value(map, f.b, y));
      map.set(`Formula · ${f.name}`, s);
    }
    return map;
  }, [inc.env, bal.env, cf.env, metrics, formulas, years]);

  const names = [...operands.keys()].sort((x, y) => x.localeCompare(y, "vi"));
  const valid = (x: string) => operands.has(x) || /^-?\d+([.,]\d+)?$/.test(x.trim());
  const canAdd = draft.name.trim() && valid(draft.a) && valid(draft.b) && !formulas.some((f) => f.name === draft.name.trim());
  const add = () => {
    const next = [...formulas, { id: String(Date.now()), name: draft.name.trim(), a: draft.a, op: draft.op, b: draft.b, fmt: draft.fmt }];
    setFormulas(next); save(next);
    setDraft({ ...draft, name: "", a: "", b: "" });
  };
  const remove = (id: string) => { const next = formulas.filter((f) => f.id !== id); setFormulas(next); save(next); };
  const opLabel = (op: Op) => OPS.find(([o]) => o === op)![1];

  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="cardhead"><h3>Your formulas</h3><span className="small faint">A {OPS.map(([, l]) => l).join(" ")} B over the stored annual values</span></div>
      <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
        <label className="small">Name<br /><input className="input" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="e.g. Profit / revenue" /></label>
        <label className="small" style={{ flex: 1, minWidth: 220 }}>A<br /><input className="input" style={{ width: "100%" }} list="ve-operands" value={draft.a} onChange={(e) => setDraft({ ...draft, a: e.target.value })} placeholder="type to search a line, a metric or a number" /></label>
        <label className="small">Operation<br />
          <select className="input" value={draft.op} onChange={(e) => setDraft({ ...draft, op: e.target.value as Op })}>{OPS.map(([o, l]) => <option key={o} value={o}>{l}</option>)}</select></label>
        <label className="small" style={{ flex: 1, minWidth: 220 }}>B<br /><input className="input" style={{ width: "100%" }} list="ve-operands" value={draft.b} onChange={(e) => setDraft({ ...draft, b: e.target.value })} placeholder="line, metric, formula or number" /></label>
        <label className="small">Show as<br />
          <select className="input" value={draft.fmt} onChange={(e) => setDraft({ ...draft, fmt: e.target.value as Fmt })}>
            <option value="auto">auto</option><option value="pct">%</option><option value="times">× (times)</option><option value="bn">VND bn</option></select></label>
        <button className="btn primary" disabled={!canAdd} onClick={add}>Add row</button>
        <datalist id="ve-operands">{names.map((n) => <option key={n} value={n} />)}</datalist>
      </div>
      {(inc.loading || bal.loading || cf.loading) && <div className="small faint" style={{ marginTop: 8 }}>Loading statement lines…</div>}
      {formulas.length > 0 && (
        <div className="tablewrap" style={{ marginTop: 12 }}>
          <table className="t">
            <thead><tr><th className="first">Formula</th>{years.map((y) => <th key={y} className="r">{y}</th>)}<th /></tr></thead>
            <tbody>
              {formulas.map((f) => {
                const s = operands.get(`Formula · ${f.name}`) ?? {};
                return (
                  <tr key={f.id}>
                    <td className="first"><b>{f.name}</b><div className="micro faint">{f.a} {opLabel(f.op)} {f.b}</div></td>
                    {years.map((y) => <td key={y} className="r num">{show(s[y] ?? null, f.fmt)}</td>)}
                    <td className="r"><button className="btn micro" onClick={() => remove(f.id)} aria-label={`Delete ${f.name}`}>✕</button></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <div className="micro faint" style={{ marginTop: 10, lineHeight: 1.6 }}>
        Your own formula, computed in this browser from the stored values (statement lines as stored by VCI, unit VND; metrics as decimals,
        e.g. 0.15 = 15%). Not verified and not used by the analysis. A dash means a missing input, an ambiguous line (same name, different
        values) or division by zero. Saved on this device and applied to every ticker.
      </div>
    </div>
  );
}

function value(map: Map<string, Series>, operand: string, year: number): number | null {
  const s = map.get(operand);
  if (s) return s[year] ?? null;
  const n = Number(operand.trim().replace(",", "."));
  return operand.trim() !== "" && Number.isFinite(n) ? n : null;
}
