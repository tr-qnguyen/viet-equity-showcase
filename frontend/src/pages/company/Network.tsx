import { useNavigate } from "react-router-dom";
import { useApi, type Company } from "../../api";
import { frameworkLabel } from "../../format";
import { Async, StatusChip } from "../../ui";

interface Edge {
  counterparty: string;
  counterparty_ticker: string | null;
  type: string;
  source?: string;
  page?: number;
  quote?: string;
}
interface Rel {
  relationships_status: string;
  supply_chain_edges: Edge[];
}
interface Peers {
  comparable_group?: { members?: string[]; confidence?: string; status?: string; reason?: string };
}

const W = 1000;
const NW = 230;
const NH = 38;
const GAP = 12;
const TOP = 34;
const MAXN = 7;

const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
const curve = (x1: number, y1: number, x2: number, y2: number) => {
  const mx = (x1 + x2) / 2;
  return `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
};

export default function Network({ ticker, company }: { ticker: string; company: Company }) {
  const rel = useApi<Rel>(`/companies/${ticker}/relationships`);
  const peers = useApi<Peers>(`/companies/${ticker}/peers`);
  const all = useApi<Company[]>("/companies?limit=100");
  const nav = useNavigate();

  return (
    <Async state={rel} rows={5}>
      {(r) => (
        <Async state={peers} rows={1}>
          {(p) => (
            <Async state={all} rows={1}>
              {(list) => {
                const names = new Map(list.map((c) => [c.ticker, c]));
                const suppliers = (r.supply_chain_edges ?? []).filter((e) => e.type === "SUPPLIER" || e.type === "INPUT_MATERIAL");
                const customers = (r.supply_chain_edges ?? []).filter((e) => e.type === "CUSTOMER");
                const members = (p.comparable_group?.members ?? []).filter((m) => m !== ticker);
                const L = suppliers.slice(0, MAXN);
                const R = members.slice(0, MAXN);
                const rows = Math.max(L.length, R.length, 1);
                const H = TOP + rows * (NH + GAP) + 10;
                const cy = TOP + (rows * (NH + GAP) - GAP) / 2;
                const ly = (i: number, n: number) => TOP + (rows * (NH + GAP) - GAP) / 2 - ((n * (NH + GAP) - GAP) / 2) + i * (NH + GAP) + NH / 2;
                const cx = W / 2;
                return (
                  <>
                    <svg className="graph" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Verified suppliers and comparable companies for ${ticker}`}>
                      <text className="colhead" x={10} y={16}>VERIFIED SUPPLIERS &amp; INPUTS</text>
                      <text className="colhead" x={cx} y={16} textAnchor="middle">THIS COMPANY</text>
                      <text className="colhead" x={W - 10} y={16} textAnchor="end">SAME-INDUSTRY COMPANIES</text>

                      {L.map((_, i) => {
                        const y = ly(i, L.length);
                        return <path key={`l${i}`} className="edge" style={{ ["--len" as string]: 600, animationDelay: `${i * 60}ms` }} d={curve(10 + NW, y, cx - 100, cy)} />;
                      })}
                      {R.map((_, i) => {
                        const y = ly(i, R.length);
                        return <path key={`r${i}`} className="edge soft" style={{ animationDelay: `${i * 60}ms` }} d={curve(cx + 100, cy, W - 10 - NW, y)} />;
                      })}

                      {L.map((e, i) => {
                        const y = ly(i, L.length);
                        const t = e.counterparty_ticker && names.get(e.counterparty_ticker) ? e.counterparty_ticker : null;
                        return (
                          <g key={`ln${i}`} className="node" style={{ cursor: t ? "pointer" : "default" }} onClick={() => t && nav(`/company/${t}`)}>
                            <title>{`${e.counterparty} · ${e.type.replace(/_/g, " ").toLowerCase()} · ${e.source ?? ""} p.${e.page ?? "?"}\n“${e.quote ?? ""}”`}</title>
                            <rect x={10} y={y - NH / 2} width={NW} height={NH} rx={8} />
                            <text x={22} y={y - 2}>{clip(e.counterparty, 30)}</text>
                            <text className="sub" x={22} y={y + 12}>{t ? `${t} · tracked` : e.type.replace(/_/g, " ").toLowerCase()} · verified</text>
                          </g>
                        );
                      })}

                      <g className="node center">
                        <rect x={cx - 100} y={cy - 30} width={200} height={60} rx={12} />
                        <text x={cx} y={cy - 4} textAnchor="middle" style={{ fontSize: 17, fontWeight: 800 }}>{ticker}</text>
                        <text className="sub" x={cx} y={cy + 16} textAnchor="middle">{clip(frameworkLabel(company.framework), 30)}</text>
                      </g>

                      {R.map((m, i) => {
                        const y = ly(i, R.length);
                        const c = names.get(m);
                        return (
                          <g key={`rn${m}`} className="node" style={{ cursor: "pointer" }} onClick={() => nav(`/company/${m}`)}>
                            <rect x={W - 10 - NW} y={y - NH / 2} width={NW} height={NH} rx={8} />
                            <text x={W - 10 - NW + 12} y={y - 2}>{m} · {clip(c?.name ?? "", 22)}</text>
                            <text className="sub" x={W - 10 - NW + 12} y={y + 12}>{c ? frameworkLabel(c.framework) : ""}</text>
                          </g>
                        );
                      })}

                      {L.length === 0 && (
                        <g>
                          <rect x={10} y={cy - 26} width={NW} height={52} rx={8} fill="none" stroke="var(--bd-strong)" strokeDasharray="4 5" />
                          <text className="sub" x={10 + NW / 2} y={cy - 3} textAnchor="middle">No verified supplier link</text>
                          <text className="sub" x={10 + NW / 2} y={cy + 13} textAnchor="middle">in the reviewed sources</text>
                        </g>
                      )}
                      {R.length === 0 && (
                        <g>
                          <rect x={W - 10 - NW} y={cy - 26} width={NW} height={52} rx={8} fill="none" stroke="var(--bd-strong)" strokeDasharray="4 5" />
                          <text className="sub" x={W - 10 - NW / 2} y={cy - 3} textAnchor="middle">No comparable company</text>
                          <text className="sub" x={W - 10 - NW / 2} y={cy + 13} textAnchor="middle">in the tracked universe</text>
                        </g>
                      )}
                    </svg>
                    <div className="row small muted" style={{ marginTop: 6, justifyContent: "space-between" }}>
                      <span className="row">
                        Supplier links: <StatusChip value={suppliers.length ? "VERIFIED" : r.relationships_status} label={suppliers.length ? `${suppliers.length} verified` : r.relationships_status.replace(/_/g, " ")} />
                        {customers.length > 0 && <span className="chip c-off">{customers.length} verified customer link{customers.length > 1 ? "s" : ""}</span>}
                        {suppliers.length > MAXN && <span className="faint">showing {MAXN} of {suppliers.length}</span>}
                      </span>
                      <span className="row">
                        Same-industry group: <StatusChip value={p.comparable_group?.confidence ?? "UNKNOWN"} label={(p.comparable_group?.confidence ?? "n/a").toLowerCase()} />
                      </span>
                    </div>
                    <div className="small faint" style={{ marginTop: 8 }}>
                      Solid lines are links quoted from official documents. Dashed lines only mean “same industry group”: they are not supplier or customer links. Two companies are never joined just for being in one industry.
                    </div>
                  </>
                );
              }}
            </Async>
          )}
        </Async>
      )}
    </Async>
  );
}
