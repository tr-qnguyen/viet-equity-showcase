import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useApi, useMany, type Company } from "./api";
import { frameworkLabel, frameworkShort } from "./format";
import { Bar, StatusChip } from "./ui";

interface Rec {
  counterparty: string;
  counterparty_ticker: string | null;
  type: string;
  source?: string;
  page?: number;
  quote?: string;
  verification?: string;
  review_reason?: string;
}
interface Rel {
  relationships_status: string;
  relationships: Rec[];
  supply_chain_edges: Rec[];
}
interface N {
  id: string;
  side: "L" | "C" | "R";
  ticker: string | null;
  name: string;
  sub: string;
  y: number;
  links: number;
  external: boolean;
}
interface E {
  id: string;
  from: N;
  to: N;
  rec: Rec;
}

// Compact rounded squares: the point is the connections, not the boxes.
const W = 1000;
const NW = 196;
const NH = 40;
const STEP = 50;
const TOP = 44;
const XL = 6;
const XC = (W - NW) / 2;
const XR = W - NW - 6;

const kind = (t: string) => (t === "CUSTOMER" ? "cus" : t === "INPUT_MATERIAL" ? "inp" : "sup");
const KIND_LABEL: Record<string, string> = { sup: "Supplier", inp: "Input material", cus: "Customer" };
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
const curve = (x1: number, y1: number, x2: number, y2: number) => {
  const m = (x1 + x2) / 2;
  return `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}`;
};

export default function IndustryMap() {
  const nav = useNavigate();
  const companies = useApi<Company[]>("/companies?limit=100");
  const list = companies.env?.data ?? [];
  const paths = useMemo(() => list.map((c) => `/companies/${c.ticker}/relationships`), [list]);
  const loaded = useMany<Rel>(paths, 8);
  const ready = list.length > 0 && loaded.done >= list.length;

  const [fw, setFw] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [hoverNode, setHoverNode] = useState<string | null>(null);
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);
  const [selEdge, setSelEdge] = useState<string | null>(null);

  const byTicker = useMemo(() => new Map(list.map((c) => [c.ticker, c])), [list]);
  const relOf = (t: string) => loaded.data[`/companies/${t}/relationships`]?.data;

  const stats = useMemo(() => {
    const out = new Map<string, { companies: number; links: number }>();
    list.forEach((c) => {
      const s = out.get(c.framework) ?? { companies: 0, links: 0 };
      s.companies += 1;
      s.links += relOf(c.ticker)?.supply_chain_edges?.length ?? 0;
      out.set(c.framework, s);
    });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list, loaded.data]);
  const frameworks = useMemo(() => [...stats.keys()].sort((a, b) => (stats.get(b)!.companies - stats.get(a)!.companies)), [stats]);
  const active = fw ?? [...stats.keys()].sort((a, b) => stats.get(b)!.links - stats.get(a)!.links)[0] ?? null;

  const model = useMemo(() => {
    if (!active || !ready) return null;
    const needle = q.trim().toLowerCase();
    const core = list
      .filter((c) => c.framework === active && (!needle || c.ticker.toLowerCase().includes(needle) || c.name.toLowerCase().includes(needle)))
      .map((c) => ({ c, n: relOf(c.ticker)?.supply_chain_edges?.length ?? 0 }))
      .sort((a, b) => b.n - a.n || a.c.ticker.localeCompare(b.c.ticker));
    const coreNodes: N[] = core.map(({ c }, i) => ({ id: `C${c.ticker}`, side: "C", ticker: c.ticker, name: c.name, sub: c.exchange, y: TOP + i * STEP, links: 0, external: false }));
    const coreBy = new Map(coreNodes.map((n) => [n.ticker!, n]));
    const left = new Map<string, N>();
    const right = new Map<string, N>();
    const edges: E[] = [];
    core.forEach(({ c }) => {
      (relOf(c.ticker)?.supply_chain_edges ?? []).forEach((rec, k) => {
        const side = rec.type === "CUSTOMER" ? "R" : "L";
        const map = side === "L" ? left : right;
        const tracked = rec.counterparty_ticker ? byTicker.get(rec.counterparty_ticker) : undefined;
        const key = tracked ? tracked.ticker : rec.counterparty;
        let node = map.get(key);
        if (!node) {
          node = { id: `${side}${key}`, side, ticker: tracked?.ticker ?? null, name: tracked ? tracked.name : rec.counterparty.split(/[(,]/)[0].trim(), sub: tracked ? frameworkShort(tracked.framework) : "External", y: 0, links: 0, external: !tracked };
          map.set(key, node);
        }
        const cn = coreBy.get(c.ticker)!;
        node.links += 1;
        cn.links += 1;
        edges.push({ id: `${c.ticker}-${k}`, from: side === "L" ? node : cn, to: side === "L" ? cn : node, rec });
      });
    });
    const place = (nodes: N[]) => {
      const wanted = nodes
        .map((n) => {
          const ys = edges.filter((e) => e.from === n || e.to === n).map((e) => (e.from === n ? e.to.y : e.from.y));
          return { n, y: ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : TOP };
        })
        .sort((a, b) => a.y - b.y);
      let last = TOP - STEP;
      wanted.forEach((w) => {
        w.n.y = Math.max(w.y, last + STEP);
        last = w.n.y;
      });
    };
    const L = [...left.values()];
    const R = [...right.values()];
    place(L);
    place(R);
    const bottom = Math.max(...[...coreNodes, ...L, ...R].map((n) => n.y + NH), TOP + NH);
    const research = core.flatMap(({ c }) => (relOf(c.ticker)?.relationships ?? []).filter((x) => x.verification !== "VERIFIED").map((x) => ({ ...x, owner: c.ticker })));
    return { coreNodes, L, R, edges, H: bottom + 20, research };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, q, list, loaded.data, byTicker, ready]);

  const sel = model?.edges.find((e) => e.id === selEdge) ?? null;
  const opacityOf = (e: E) => (hoverEdge ? (hoverEdge === e.id ? 1 : 0.12) : hoverNode ? (e.from.id === hoverNode || e.to.id === hoverNode ? 1 : 0.1) : 1);
  const nodeDim = (n: N) => (hoverNode && n.id !== hoverNode && !model!.edges.some((e) => (e.from.id === hoverNode && e.to.id === n.id) || (e.to.id === hoverNode && e.from.id === n.id)) ? 0.35 : 1);

  const renderNode = (n: N) => {
    const x = n.side === "L" ? XL : n.side === "C" ? XC : XR;
    return (
      <g key={n.id} className={`cnode${n.external ? " ext" : ""}${hoverNode === n.id ? " hot" : ""}`} style={{ opacity: nodeDim(n), cursor: n.ticker ? "pointer" : "default" }} onPointerEnter={() => setHoverNode(n.id)} onPointerLeave={() => setHoverNode(null)} onClick={() => n.ticker && nav(`/company/${n.ticker}`)}>
        <title>{n.ticker ? `${n.ticker} · ${n.name}` : n.name}</title>
        <rect className="box" x={x} y={n.y} width={NW} height={NH} rx={10} />
        {n.ticker ? (
          <>
            <text className="tk-t" x={x + 12} y={n.y + 17}>{n.ticker}</text>
            <text className="nm" x={x + 14 + n.ticker.length * 8.5 + 6} y={n.y + 17}>{clip(n.name, 22 - n.ticker.length)}</text>
          </>
        ) : (
          <text className="nm" x={x + 12} y={n.y + 17}>{clip(n.name, 27)}</text>
        )}
        <text className="sb" x={x + 12} y={n.y + 31}>{n.sub}</text>
        {n.links > 0 && (
          <g>
            <circle className="cnt" cx={x + NW - 16} cy={n.y + NH / 2} r={9} />
            <text className="cnt-t" x={x + NW - 16} y={n.y + NH / 2 + 3.5} textAnchor="middle">{n.links}</text>
          </g>
        )}
      </g>
    );
  };

  const total = list.length;
  const verified = model?.edges.length ?? 0;
  const research = model?.research.length ?? 0;

  return (
    <section>
      <div className="pagehead" style={{ marginBottom: 12 }}>
        <div>
          <h1>Industry map</h1>
          <p className="sub">Suppliers on the left, companies of the same industry in the centre, customers on the right. A line appears only where an official document quotes the relationship.</p>
        </div>
        <span className="chip c-ok">Verified records only</span>
      </div>

      {!ready && total > 0 && (
        <div style={{ marginBottom: 12 }}>
          <div className="small muted" style={{ marginBottom: 6 }}>Loading relationship records… {loaded.done} / {total}</div>
          <Bar pct={(loaded.done / total) * 100} />
        </div>
      )}

      <div className="pills" role="group" aria-label="Industry">
        {frameworks.map((f) => (
          <button key={f} className={`pill${active === f ? " on" : ""}`} onClick={() => { setFw(f); setSelEdge(null); setHoverNode(null); }} aria-pressed={active === f}>
            {frameworkShort(f)} <small>{stats.get(f)!.companies}</small>
          </button>
        ))}
      </div>

      <div className="panel">
        <div className="cardhead" style={{ marginBottom: 10 }}>
          <h3>{active ? frameworkLabel(active) : ""}</h3>
          <span className="small faint">{model?.coreNodes.length ?? 0} companies · {verified} verified links</span>
        </div>
        <div className="toolbar">
          <input className="input" style={{ width: 210 }} placeholder="Find ticker or company" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Find ticker or company" />
          <div className="glegend" style={{ marginLeft: "auto" }}>
            <span><i />Supplier</span><span><i className="cus" />Customer</span>
          </div>
        </div>

        {model && (
          <svg className="chain" viewBox={`0 0 ${W} ${model.H}`} role="img" aria-label={`Supply relationships around ${active}`}>
            <defs>
              <marker id="arr-sup" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="var(--c3)" /></marker>
              <marker id="arr-cus" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="var(--c5)" /></marker>
            </defs>
            <text className="colhead" x={XL + 4} y={22}>SUPPLIERS</text>
            <text className="colhead" x={W / 2} y={22} textAnchor="middle">SAME INDUSTRY</text>
            <text className="colhead" x={W - 10} y={22} textAnchor="end">CUSTOMERS</text>

            {model.L.length === 0 && (
              <g>
                <rect className="empty-col" x={XL} y={TOP} width={NW} height={NH} rx={10} />
                <text className="sb" x={XL + NW / 2} y={TOP + 24} textAnchor="middle">No verified supplier link</text>
              </g>
            )}
            {model.R.length === 0 && (
              <g>
                <rect className="empty-col" x={XR} y={TOP} width={NW} height={NH} rx={10} />
                <text className="sb" x={XR + NW / 2} y={TOP + 24} textAnchor="middle">No verified customer link</text>
              </g>
            )}

            {model.edges.map((e) => {
              const k = kind(e.rec.type);
              const left = e.from.side === "L";
              const x1 = left ? XL + NW : XC + NW;
              const x2 = left ? XC : XR;
              const d = curve(x1, e.from.y + NH / 2, x2 - 3, e.to.y + NH / 2);
              const my = (e.from.y + e.to.y) / 2 + NH / 2;
              return (
                <g key={e.id} style={{ opacity: opacityOf(e), color: k === "cus" ? "var(--c5)" : "var(--c3)" }}>
                  <path className={`link ${k}${selEdge === e.id ? " sel" : ""}`} style={{ ["--len" as string]: 900 }} d={d} markerEnd={k === "cus" ? "url(#arr-cus)" : "url(#arr-sup)"} />
                  <circle cx={(x1 + x2) / 2} cy={my} r={3} fill="currentColor" />
                  <path className="hit" d={d} onPointerEnter={() => setHoverEdge(e.id)} onPointerLeave={() => setHoverEdge(null)} onClick={() => setSelEdge(selEdge === e.id ? null : e.id)}>
                    <title>{`${KIND_LABEL[k]}: ${e.from.ticker ?? e.from.name} → ${e.to.ticker ?? e.to.name}`}</title>
                  </path>
                </g>
              );
            })}

            {model.L.map(renderNode)}
            {model.coreNodes.map(renderNode)}
            {model.R.map(renderNode)}
          </svg>
        )}

        <div className="ledger">
          <div>
            {sel ? (
              <div className="evidence">
                <b>{KIND_LABEL[kind(sel.rec.type)]}</b> · {sel.from.ticker ?? sel.from.name} → {sel.to.ticker ?? sel.to.name} <StatusChip value={sel.rec.verification ?? "VERIFIED"} />
                <div className="faint small">{sel.rec.source} · page {sel.rec.page ?? "n/a"}</div>
                {sel.rec.quote && <div style={{ fontStyle: "italic" }}>“{sel.rec.quote}”</div>}
              </div>
            ) : (
              <p className="small muted" style={{ lineHeight: 1.7, margin: 0 }}>Hover a company to isolate its links, click a line to read the evidence, click a company to open it.</p>
            )}
          </div>
          <div className="stats-inline">
            <span><b style={{ color: "var(--c2)" }}>{verified}</b>verified</span>
            <span><b style={{ color: "var(--c3)" }}>{research}</b>need research</span>
          </div>
        </div>

        {model && model.research.length > 0 && (
          <div style={{ marginTop: 14 }}>
            <div className="small faint" style={{ marginBottom: 6 }}>Need research · drawn only after an official document confirms them</div>
            <div className="tablewrap">
              <table className="t">
                <thead><tr><th>Company</th><th>Counterparty</th><th>Type</th><th>Why it is not verified</th></tr></thead>
                <tbody>
                  {model.research.slice(0, 8).map((r, i) => (
                    <tr key={i}>
                      <td className="tk">{r.owner}</td>
                      <td>{r.counterparty}</td>
                      <td className="muted">{r.type.replace(/_/g, " ").toLowerCase()}</td>
                      <td className="muted small">{r.review_reason ?? "awaiting review"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {model.research.length > 8 && <div className="small faint" style={{ marginTop: 6 }}>+{model.research.length - 8} more records</div>}
          </div>
        )}
      </div>
    </section>
  );
}
