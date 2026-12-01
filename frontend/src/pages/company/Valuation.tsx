import { useEffect, useMemo, useRef, useState } from "react";
import { useApi } from "../../api";
import { STATIC } from "../../staticDemo";
import { DASH, fmtBn } from "../../format";
import { Async, StatusChip } from "../../ui";

// User-driven intrinsic valuation. All arithmetic is done by the backend (valuation_engine.py) through a stateless POST;
// this page only collects the user's inputs, shows the result and lets the user export it. Nothing is stored anywhere.
type Line = { value: number; label: string; status: string; unit?: string; flags?: string[]; audit_class?: string;
  source?: { table: string; item_id: string; year: number }; formula?: string };
interface Inputs {
  ticker: string; company_kind: string; method: "fcff" | "residual_income"; base_year: number; as_of: string;
  actual: Record<string, Line>; derived: Record<string, Line>; history: Record<string, Record<string, number>>;
  share_suggestions: { basis: string; value: number; as_of: string; note: string }[]; flags: string[]; fingerprint: string;
}
type Scenario = { rows: Record<string, string[]>; rate: string; g: string; mode: string; pe: string; pb: string };
type Name = "bear" | "base" | "bull";

const FCFF_ROWS: [string, string][] = [["revenue_growth", "Revenue growth"], ["ebit_margin", "EBIT margin (core)"], ["tax_rate", "Tax rate"],
  ["da_pct", "D&A, % of revenue"], ["capex_pct", "CAPEX, % of revenue"], ["nwc_pct", "Operating NWC, % of revenue"]];
const RI_ROWS: [string, string][] = [["roe", "ROE"], ["payout", "Cash payout ratio"]];
const NAMES: Name[] = ["bear", "base", "bull"];
const vnd = (v: number | null | undefined) => (v === null || v === undefined || !Number.isFinite(v) ? DASH : Math.round(v).toLocaleString("en-US"));
const pct = (v: number | null | undefined, d = 1) => (v === null || v === undefined || !Number.isFinite(v) ? DASH : `${(v * 100).toFixed(d)}%`);
const today = () => new Date().toISOString().slice(0, 10);
const emptyScenario = (rows: [string, string][], n: number): Scenario =>
  ({ rows: Object.fromEntries(rows.map(([k]) => [k, Array(n).fill("")])), rate: "", g: "", mode: "growth", pe: "", pb: "" });

export default function Valuation({ ticker }: { ticker: string }) {
  const state = useApi<Inputs>(`/companies/${ticker}/valuation-inputs`);
  return <Async state={state} rows={8}>{(d) => d ? <Calculator inputs={d} /> : <div className="empty">No stored statements.</div>}</Async>;
}

function Calculator({ inputs }: { inputs: Inputs }) {
  const rows = inputs.method === "fcff" ? FCFF_ROWS : RI_ROWS;
  const [price, setPrice] = useState("");
  const [priceDate, setPriceDate] = useState("");
  const [shares, setShares] = useState("");
  const [sharesAsOf, setSharesAsOf] = useState("");
  const [years, setYears] = useState(5);
  const [midYear, setMidYear] = useState(false);
  const [sti, setSti] = useState(false);
  const [override, setOverride] = useState("");
  const [adjust, setAdjust] = useState<{ label: string; amount: string; note: string }[]>([]);
  const [scen, setScen] = useState<Record<Name, Scenario>>(() => ({ bear: emptyScenario(rows, 5), base: emptyScenario(rows, 5), bull: emptyScenario(rows, 5) }));
  const [active, setActive] = useState<Name[]>(["base"]);
  const [tab, setTab] = useState<Name>("base");
  const [weights, setWeights] = useState<Record<string, string>>({});
  const [copied, setCopied] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [problems, setProblems] = useState<{ field: string; message: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [imported, setImported] = useState<any>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  // resize every row when the number of years changes (new years start empty: no hidden default)
  useEffect(() => {
    setScen((s) => Object.fromEntries(NAMES.map((n) => [n, { ...s[n], rows: Object.fromEntries(rows.map(([k]) =>
      [k, Array.from({ length: years }, (_, i) => s[n].rows[k]?.[i] ?? "")])) }])) as Record<Name, Scenario>);
  }, [years]); // eslint-disable-line react-hooks/exhaustive-deps

  const request = useMemo(() => {
    const rate = inputs.method === "fcff" ? "wacc" : "coe";
    const scenarios = Object.fromEntries(active.map((n) => [n, {
      ...Object.fromEntries(rows.map(([k]) => [k, scen[n].rows[k].map((x) => (x === "" ? null : Number(x)))])),
      [rate]: scen[n].rate === "" ? null : Number(scen[n].rate), terminal_growth: scen[n].g === "" ? null : Number(scen[n].g),
      ...(inputs.method === "residual_income" ? { terminal_mode: scen[n].mode } : {}),
      ...(scen[n].pe ? { target_pe: Number(scen[n].pe) } : {}), ...(scen[n].pb ? { target_pb: Number(scen[n].pb) } : {}),
    }]));
    const w = active.length > 1 && active.every((n) => weights[n]) ? Object.fromEntries(active.map((n) => [n, Number(weights[n])])) : undefined;
    return { ticker: inputs.ticker, price: price === "" ? null : Number(price), price_date: priceDate, today: today(),
      shares: shares === "" ? null : Number(shares), shares_as_of: sharesAsOf, years, mid_year: midYear,
      include_short_term_investments: sti, override_invalid_base: override || undefined, scenarios, weights: w,
      other_adjustments: adjust.filter((a) => a.amount !== "").map((a) => ({ label: a.label, amount: Number(a.amount) * 1e9, note: a.note })) };
  }, [inputs, price, priceDate, shares, sharesAsOf, years, midYear, sti, override, scen, active, weights, adjust, rows]);

  useEffect(() => {
    if (STATIC) {
      setProblems([{ field: "", message: "The calculator runs in the Python API, which the online demo does not include. Clone the repository and run it locally (README, 4 steps)." }]);
      return;
    }
    const t = window.setTimeout(async () => {
      setBusy(true);
      try {
        const r = await fetch("/api/v1/valuation/compute", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(request) });
        const body = await r.json();
        if (r.ok) { setResult(body.data); setProblems([]); } else { setResult(null); setProblems(body.error?.problems ?? [{ field: "", message: body.error?.message ?? r.statusText }]); }
      } catch { setProblems([{ field: "", message: "The API is not reachable." }]); }
      setBusy(false);
    }, 450);
    return () => window.clearTimeout(t);
  }, [request]);

  const setCell = (n: Name, k: string, i: number, v: string) => setScen((s) => ({ ...s, [n]: { ...s[n], rows: { ...s[n].rows, [k]: s[n].rows[k].map((x, j) => (j === i ? v : x)) } } }));
  const fillRow = (n: Name, k: string, v: string) => setScen((s) => ({ ...s, [n]: { ...s[n], rows: { ...s[n].rows, [k]: Array(years).fill(v) } } }));
  const setField = (n: Name, f: keyof Scenario, v: string) => setScen((s) => ({ ...s, [n]: { ...s[n], [f]: v } }));
  const histYears = Object.keys(inputs.history).sort();
  const avg = (k: string) => { const v = histYears.map((y) => inputs.history[y][k]).filter((x) => x !== undefined); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
  const copyHistory = () => {
    rows.forEach(([k]) => { const a = avg(k); if (a !== null) fillRow(tab, k, (a * 100).toFixed(2)); });
    setCopied(true);
  };
  const bad = new Set(problems.map((p) => p.field.split("[")[0]));

  const exportJson = () => download(new Blob([JSON.stringify({ kind: "viet-equity-valuation", request, result, exported_at: new Date().toISOString() }, null, 1)], { type: "application/json" }),
    `valuation_${inputs.ticker}_${priceDate || "undated"}.json`);
  const exportXlsx = async () => {
    const r = await fetch("/api/v1/valuation/export.xlsx", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(request) });
    if (r.ok) download(await r.blob(), `valuation_${inputs.ticker}_${priceDate || "undated"}.xlsx`);
  };
  const importJson = async (file: File) => {
    const saved = JSON.parse(await file.text());
    if (saved.kind !== "viet-equity-valuation" || saved.request?.ticker !== inputs.ticker) { setProblems([{ field: "import", message: "Not a valuation file for this ticker." }]); return; }
    const q = saved.request;
    setPrice(String(q.price ?? "")); setPriceDate(q.price_date ?? ""); setShares(String(q.shares ?? "")); setSharesAsOf(q.shares_as_of ?? "");
    setYears(q.years ?? 5); setMidYear(!!q.mid_year); setSti(!!q.include_short_term_investments); setOverride(q.override_invalid_base ?? "");
    const rate = inputs.method === "fcff" ? "wacc" : "coe";
    const names = Object.keys(q.scenarios) as Name[];
    setActive(names);
    setScen((s) => ({ ...s, ...Object.fromEntries(names.map((n) => [n, { rows: Object.fromEntries(rows.map(([k]) => [k, (q.scenarios[n][k] ?? []).map((x: number | null) => (x === null ? "" : String(x)))])),
      rate: String(q.scenarios[n][rate] ?? ""), g: String(q.scenarios[n].terminal_growth ?? ""), mode: q.scenarios[n].terminal_mode ?? "growth",
      pe: q.scenarios[n].target_pe ? String(q.scenarios[n].target_pe) : "", pb: q.scenarios[n].target_pb ? String(q.scenarios[n].target_pb) : "" }])) }));
    setAdjust((q.other_adjustments ?? []).map((a: any) => ({ label: a.label, amount: String(a.amount / 1e9), note: a.note })));
    setImported(saved);
  };

  return (
    <div className="stack">
      <div className="callout small">
        <b>Your valuation, based on your assumptions. Not investment advice.</b> Stored figures are FY{inputs.base_year} (as of {inputs.as_of}); every assumption
        cell starts empty and nothing is saved on the server. Method: <b>{inputs.method === "fcff" ? "DCF, free cash flow to the firm" : "Residual income (equity), for financial institutions"}</b>.
        {inputs.flags.length > 0 && <ul className="micro" style={{ margin: "8px 0 0", paddingLeft: 18 }}>{inputs.flags.map((f, i) => <li key={i}>{f}</li>)}</ul>}
      </div>

      <section className="card">
        <div className="cardhead"><h3>1 · Market data you enter</h3><span className="small faint">no price feed: type today's price and its date</span></div>
        <div className="row" style={{ gap: 12, flexWrap: "wrap", alignItems: "flex-end" }}>
          <Field label="Price (VND per share)" bad={bad.has("price")}><input className="input" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} placeholder="e.g. 26500" /></Field>
          <Field label="Price date" bad={bad.has("price_date")}><input className="input" type="date" value={priceDate} max={today()} onChange={(e) => setPriceDate(e.target.value)} /></Field>
          <Field label="Shares outstanding" bad={bad.has("shares")}><input className="input" inputMode="numeric" value={shares} onChange={(e) => setShares(e.target.value)} placeholder="confirm a number" /></Field>
          <Field label="Shares as of" bad={bad.has("shares_as_of")}><input className="input" type="date" value={sharesAsOf} onChange={(e) => setSharesAsOf(e.target.value)} /></Field>
        </div>
        <div className="small" style={{ marginTop: 10 }}>
          Suggestions (click to use, then check it):
          {inputs.share_suggestions.map((s) => (
            <button key={s.basis} className="btn micro" style={{ marginLeft: 8 }} title={s.note} onClick={() => { setShares(String(Math.round(s.value))); setSharesAsOf(s.as_of); }}>
              {Math.round(s.value).toLocaleString("en-US")} · {s.basis === "DERIVED_PAID_IN" ? `paid-in capital / 10,000 at ${s.as_of}` : `VCI listed shares, ${s.as_of}`}
            </button>))}
          <div className="micro faint" style={{ marginTop: 4 }}>Stock dividends or new issues after the year end change the share count (e.g. HPG +10 %, ACB +13 % in 2026): use the current number.</div>
        </div>
      </section>

      <section className="card">
        <div className="cardhead"><h3>2 · Stored values used (FY{inputs.base_year})</h3><span className="small faint">VND bn · source line · audit check</span></div>
        <div className="tablewrap"><table className="t">
          <thead><tr><th>Item</th><th className="r">VND bn</th><th>Source</th><th>Audit</th><th>Flags</th></tr></thead>
          <tbody>
            {Object.entries(inputs.actual).filter(([k]) => k !== "eps_reported").map(([k, l]) => (
              <tr key={k}><td>{l.label}</td><td className="r num">{fmtBn(l.value)}</td><td className="micro faint">{l.source?.table}.{l.source?.item_id} {l.source?.year}</td>
                <td><StatusChip value={l.audit_class === "verified" ? "OK" : l.audit_class === "invalid" ? "WARNING" : "PARTIAL"} label={l.audit_class} /></td><td className="micro">{l.flags?.join("; ")}</td></tr>))}
            {Object.entries(inputs.derived).map(([k, l]) => (
              <tr key={k}><td><b>{l.label}</b> <span className="micro faint">derived</span></td><td className="r num">{fmtBn(l.value)}</td><td className="micro faint" colSpan={3}>{l.formula}</td></tr>))}
          </tbody>
        </table></div>
      </section>

      <section className="card">
        <div className="cardhead"><h3>3 · Your assumptions</h3>
          <div className="row" style={{ gap: 8 }}>
            <label className="small">Years <select className="input" value={years} onChange={(e) => setYears(Number(e.target.value))}>{[5, 6, 7, 8, 9, 10].map((n) => <option key={n}>{n}</option>)}</select></label>
            <label className="small"><input type="checkbox" checked={midYear} onChange={(e) => setMidYear(e.target.checked)} /> mid-year discounting</label>
          </div>
        </div>
        <div className="tabs" role="tablist" style={{ marginBottom: 10 }}>
          {NAMES.map((n) => (
            <button key={n} role="tab" aria-selected={tab === n} className={tab === n ? "active" : ""} onClick={() => setTab(n)}>
              {n}{n !== "base" && <input type="checkbox" style={{ marginLeft: 6 }} checked={active.includes(n)} title="include this scenario"
                onChange={(e) => setActive((a) => (e.target.checked ? [...a, n] : a.filter((x) => x !== n)))} onClick={(e) => e.stopPropagation()} />}
            </button>))}
        </div>
        {tab !== "base" && !active.includes(tab) && <div className="small faint" style={{ marginBottom: 8 }}>Tick the box on the tab to include the {tab} scenario.</div>}
        {copied && <div className="callout small" style={{ marginBottom: 8 }}>Assumptions copied from the FY{histYears[0]}–{histYears[histYears.length - 1]} average. They are history, not a forecast: change them.</div>}
        <div className="tablewrap"><table className="t">
          <thead><tr><th>% (type 12 for 12 %)</th><th>History FY{histYears[0]}–{histYears[histYears.length - 1]}</th><th>All years</th>
            {Array.from({ length: years }, (_, i) => <th key={i} className="r">{inputs.base_year + i + 1}</th>)}</tr></thead>
          <tbody>
            {rows.map(([k, label]) => (
              <tr key={k}><td>{label}</td>
                <td className="micro faint">{histYears.map((y) => inputs.history[y][k] !== undefined ? `${y.slice(2)}: ${pct(inputs.history[y][k])}` : null).filter(Boolean).join(" · ") || DASH}</td>
                <td><input className="input" style={{ width: 70 }} aria-label={`${label}, all years`} onChange={(e) => fillRow(tab, k, e.target.value)} placeholder="all" /></td>
                {scen[tab].rows[k].map((v, i) => (
                  <td key={i}><input className="input num" style={{ width: 70, borderColor: v === "" && problems.length ? "var(--dn)" : undefined }}
                    aria-label={`${label} ${inputs.base_year + i + 1}`} value={v} onChange={(e) => setCell(tab, k, i, e.target.value)} /></td>))}
              </tr>))}
          </tbody>
        </table></div>
        <div className="row" style={{ gap: 12, flexWrap: "wrap", marginTop: 12, alignItems: "flex-end" }}>
          <Field label={inputs.method === "fcff" ? "WACC %" : "Cost of equity %"} bad={bad.has(`${tab}.${inputs.method === "fcff" ? "wacc" : "coe"}`)}><input className="input" value={scen[tab].rate} onChange={(e) => setField(tab, "rate", e.target.value)} /></Field>
          <Field label="Terminal growth %" bad={bad.has(`${tab}.terminal_growth`)}><input className="input" value={scen[tab].g} onChange={(e) => setField(tab, "g", e.target.value)} /></Field>
          {inputs.method === "residual_income" && <Field label="After year N"><select className="input" value={scen[tab].mode} onChange={(e) => setField(tab, "mode", e.target.value)}>
            <option value="growth">residual income grows at g</option><option value="fade_to_coe">ROE fades to COE (TV = 0)</option></select></Field>}
          <Field label="Target P/E (optional)"><input className="input" value={scen[tab].pe} onChange={(e) => setField(tab, "pe", e.target.value)} /></Field>
          <Field label="Target P/B (optional)"><input className="input" value={scen[tab].pb} onChange={(e) => setField(tab, "pb", e.target.value)} /></Field>
          <button className="btn" onClick={copyHistory} title="Fill this scenario with the historical averages. They are not a forecast.">Copy history average</button>
        </div>
        {active.length > 1 && <div className="row small" style={{ gap: 8, marginTop: 10 }}>Weights (%, total 100, optional):
          {active.map((n) => <label key={n}>{n} <input className="input" style={{ width: 60 }} value={weights[n] ?? ""} onChange={(e) => setWeights({ ...weights, [n]: e.target.value })} /></label>)}</div>}
        <details style={{ marginTop: 12 }}><summary className="small">Equity bridge options</summary>
          {inputs.method === "fcff" && <label className="small"><input type="checkbox" checked={sti} onChange={(e) => setSti(e.target.checked)} /> add short-term investments to cash</label>}
          <div className="small" style={{ marginTop: 6 }}>Your adjustments (VND bn, + adds to equity; a note is required):</div>
          {adjust.map((a, i) => (<div key={i} className="row" style={{ gap: 6, marginTop: 4 }}>
            <input className="input" placeholder="label" value={a.label} onChange={(e) => setAdjust(adjust.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))} />
            <input className="input" placeholder="VND bn" style={{ width: 100 }} value={a.amount} onChange={(e) => setAdjust(adjust.map((x, j) => (j === i ? { ...x, amount: e.target.value } : x)))} />
            <input className="input" placeholder="note (source, reason)" style={{ flex: 1 }} value={a.note} onChange={(e) => setAdjust(adjust.map((x, j) => (j === i ? { ...x, note: e.target.value } : x)))} />
            <button className="btn micro" onClick={() => setAdjust(adjust.filter((_, j) => j !== i))} aria-label="Remove">✕</button></div>))}
          <button className="btn micro" style={{ marginTop: 6 }} onClick={() => setAdjust([...adjust, { label: "", amount: "", note: "" }])}>+ adjustment</button>
          {inputs.flags.some((f) => f.startsWith("BASE_YEAR_INVALID")) && <Field label="Use the INVALID base year anyway: your note"><input className="input" value={override} onChange={(e) => setOverride(e.target.value)} /></Field>}
        </details>
      </section>

      {imported && <div className="callout small">Imported a valuation exported on {String(imported.exported_at).slice(0, 10)}.
        {imported.result?.inputs_fingerprint && imported.result.inputs_fingerprint !== inputs.fingerprint
          ? " The stored data has changed since then: the result below uses today's data." : " The stored data is unchanged."}
        {imported.result?.scenarios?.base && ` Saved base fair value: ${vnd(imported.result.scenarios.base.fair_value_per_share)} VND.`}</div>}

      {problems.length > 0 && <div className="callout small"><b>{busy ? "Checking…" : "To compute, complete or fix:"}</b>
        <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>{problems.slice(0, 12).map((p, i) => <li key={i}>{p.message}</li>)}{problems.length > 12 && <li>… {problems.length - 12} more</li>}</ul></div>}

      {result && <Results r={result} method={inputs.method} onJson={exportJson} onXlsx={exportXlsx} />}
      <div className="row" style={{ gap: 8 }}>
        <button className="btn" onClick={() => fileRef.current?.click()}>Import a saved valuation (.json)</button>
        <input ref={fileRef} type="file" accept="application/json,.json" hidden onChange={(e) => e.target.files?.[0] && importJson(e.target.files[0])} />
      </div>
    </div>
  );
}

function Field({ label, bad, children }: { label: string; bad?: boolean; children: React.ReactNode }) {
  return <label className="small" style={{ display: "grid", gap: 4, color: bad ? "var(--dn)" : undefined }}>{label}{children}</label>;
}

function Results({ r, method, onJson, onXlsx }: { r: any; method: string; onJson: () => void; onXlsx: () => void }) {
  const [show, setShow] = useState<string>("base");
  const s = r.scenarios[show] ?? r.scenarios.base;
  const sens = r.sensitivity;
  return (
    <>
      <section className="card">
        <div className="cardhead"><h3>4 · Result</h3>
          <div className="row" style={{ gap: 8 }}>
            <button className="btn" onClick={onJson}>Export .json</button><button className="btn" onClick={onXlsx}>Export Excel</button>
            <button className="btn" onClick={() => window.print()}>Print / PDF</button></div></div>
        <div className="grid g3">
          {Object.entries(r.scenarios).map(([n, x]: [string, any]) => (
            <button key={n} className={`card ${show === n ? "hover" : ""}`} style={{ textAlign: "left", cursor: "pointer", outline: show === n ? "2px solid var(--ac)" : undefined }} onClick={() => setShow(n)}>
              <div className="eyebrow">{n}</div>
              <div style={{ fontSize: 26, fontWeight: 700 }}>{vnd(x.fair_value_per_share)} <span className="small faint">VND / share</span></div>
              <div className="small">Upside / downside <b>{pct(x.upside)}</b> <span className="micro faint">(FV ÷ price − 1)</span></div>
              <div className="small">Margin of safety <b>{x.margin_of_safety === null ? "n/a" : pct(x.margin_of_safety)}</b> <span className="micro faint">((FV − price) ÷ FV)</span></div>
            </button>))}
        </div>
        {r.weighted_fair_value_per_share !== null && <p className="small">Probability-weighted fair value: <b>{vnd(r.weighted_fair_value_per_share)} VND</b></p>}
        <p className="micro faint">Price {vnd(r.price.value)} VND entered for {r.price.date} ({r.price.age_days} days old) · shares {vnd(r.shares.value)} as of {r.shares.as_of} · data as of {r.as_of} · {r.engine_version}</p>
        {r.warnings.length > 0 && <ul className="small" style={{ paddingLeft: 18 }}>{r.warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}</ul>}
      </section>

      <section className="card">
        <div className="cardhead"><h3>Projection · {show}</h3><span className="small faint">VND bn</span></div>
        <div className="tablewrap"><table className="t">
          <thead><tr><th>Line</th>{s.projection.map((p: any) => <th key={p.t} className="r">{p.year}</th>)}</tr></thead>
          <tbody>
            {(method === "fcff"
              ? [["revenue", "Revenue"], ["ebit", "EBIT (core)"], ["tax", "Tax"], ["nopat", "NOPAT"], ["da", "+ D&A"], ["capex", "− CAPEX"], ["delta_nwc", "− Change in NWC"], ["fcff", "FCFF"], ["pv_fcff", "PV of FCFF"]]
              : [["book_value_open", "Book value, opening"], ["net_income", "Net income"], ["dividends", "Dividends"], ["residual_income", "Residual income"], ["book_value_close", "Book value, closing"], ["pv_ri", "PV of RI"]]
            ).map(([k, label]) => <tr key={k}><td>{["fcff", "residual_income"].includes(k) ? <b>{label}</b> : label}</td>{s.projection.map((p: any) => <td key={p.t} className="r num">{fmtBn(p[k])}</td>)}</tr>)}
            <tr><td className="micro faint">Discount factor</td>{s.projection.map((p: any) => <td key={p.t} className="r micro faint">{p.discount_factor.toFixed(4)}</td>)}</tr>
          </tbody>
        </table></div>
      </section>

      <div className="grid g2">
        <section className="card">
          <div className="cardhead"><h3>Terminal value and bridge · {show}</h3></div>
          <p className="small">{s.terminal.formula}: rate {pct(s.terminal.rate, 2)}, g {pct(s.terminal.growth, 2)} → TV {fmtBn(s.terminal.value)} bn, present value {fmtBn(s.terminal.pv)} bn
            {s.tv_share !== null && <> ({pct(s.tv_share, 0)} of {method === "fcff" ? "EV" : "equity"})</>}.</p>
          <table className="t"><tbody>
            {s.bridge.map((b: any, i: number) => <tr key={i}><td>{b.label}{b.note && <div className="micro faint">{b.note}</div>}</td><td className="r num">{fmtBn(b.amount)}</td>
              <td className="micro faint">{typeof b.source === "string" ? b.source : b.source?.item_id ? `${b.source.table}.${b.source.item_id} ${b.source.year}` : b.source?.formula ?? ""}</td></tr>)}
            <tr><td><b>Equity value</b></td><td className="r num"><b>{fmtBn(s.equity_value)}</b></td><td className="micro faint">VND bn</td></tr>
          </tbody></table>
          {s.justified_pb && <p className="small">Cross-check: justified P/B = {s.justified_pb.formula} = {s.justified_pb.value.toFixed(2)}x → {vnd(s.justified_pb.fair_value_per_share)} VND / share</p>}
          {s.multiples?.pe && <p className="small">P/E cross-check: EPS {vnd(s.multiples.pe.eps)} × {s.multiples.pe.target_pe} = {vnd(s.multiples.pe.fair_value_per_share)} VND <span className="micro faint">({s.multiples.pe.eps_basis}; reported EPS {vnd(s.multiples.pe.eps_reported)})</span></p>}
          {s.multiples?.pb && <p className="small">P/B cross-check: BVPS {vnd(s.multiples.pb.bvps)} × {s.multiples.pb.target_pb} = {vnd(s.multiples.pb.fair_value_per_share)} VND</p>}
        </section>
        <section className="card">
          <div className="cardhead"><h3>Sensitivity · base</h3><span className="small faint">fair value per share, VND</span></div>
          <div className="tablewrap"><table className="t">
            <thead><tr><th>{sens.rows.toUpperCase()} \ g</th>{sens.growths.map((g: number) => <th key={g} className="r">{pct(g, 2)}</th>)}</tr></thead>
            <tbody>{sens.grid.map((row: any[], i: number) => (
              <tr key={i}><th>{pct(sens.rates[i], 2)}</th>{row.map((c, j) => (
                <td key={j} className="r num" title={c.tv_share_high ? "terminal value above 75 % of the total" : undefined}
                  style={{ color: c.fair_value_per_share === null ? undefined : c.upside >= 0 ? "var(--up)" : "var(--dn)", fontWeight: i === 2 && j === 2 ? 700 : undefined, fontStyle: c.tv_share_high ? "italic" : undefined }}>
                  {c.fair_value_per_share === null ? DASH : vnd(c.fair_value_per_share)}</td>))}</tr>))}</tbody>
          </table></div>
          <p className="micro faint">Green = above the price you entered. — = rate not above growth (undefined). Italic = terminal value above 75 %.</p>
        </section>
      </div>

      <details className="card"><summary><b>Show working</b> (every step with its numbers)</summary>
        <pre className="micro" style={{ whiteSpace: "pre-wrap", lineHeight: 1.6 }}>{r.trace.join("\n")}</pre></details>
    </>
  );
}

function download(blob: Blob, name: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
