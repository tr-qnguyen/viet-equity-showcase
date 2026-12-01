import { useEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { useNavigate } from "react-router-dom";
import { hierarchy, treemap, treemapSquarify } from "d3-hierarchy";
import { scaleLinear } from "d3-scale";
import { interpolateRgb } from "d3-interpolate";
import { useMany, type Company, type MetricsData } from "./api";
import { fmtBn, fmtPct, frameworkLabel } from "./format";
import { Bar } from "./ui";

type SizeKey = "revenue" | "net_profit";
type ColorKey = "roe_parent" | "roe" | "net_profit_parent_growth";

const SIZES: { id: SizeKey; label: string }[] = [
  { id: "revenue", label: "Revenue" },
  { id: "net_profit", label: "Net profit" },
];
const COLORS: { id: ColorKey; label: string; limit: number }[] = [
  { id: "roe_parent", label: "ROE (parent)", limit: 0.3 },
  { id: "roe", label: "ROE (total basis)", limit: 0.3 },
  { id: "net_profit_parent_growth", label: "Parent profit growth", limit: 0.5 },
];

// Red / green on a neutral midpoint, the colours readers expect. The legend and title say these are fundamentals, not price moves.
const NEG = "#d6404e";
const MID = "#364152";
const POS = "#17b26a";

interface Rec {
  c: Company;
  size: number | null;
  color: number | null;
  revenue: number | null;
  roe: number | null;
  growth: number | null;
  sizeWhy?: string;
}

function useBox(ref: React.RefObject<HTMLDivElement | null>) {
  const [w, setW] = useState(900);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(320, Math.floor(e.contentRect.width))));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, [ref]);
  return w;
}

export default function Heatmap({ companies }: { companies: Company[] }) {
  const nav = useNavigate();
  const paths = useMemo(() => companies.map((c) => `/companies/${c.ticker}/metrics`), [companies]);
  const loaded = useMany<MetricsData>(paths, 8);
  const [size, setSize] = useState<SizeKey>("revenue");
  const [color, setColor] = useState<ColorKey>("roe_parent");
  const [fw, setFw] = useState("all");
  const [year, setYear] = useState<string | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const width = useBox(wrap);
  const [tip, setTip] = useState<{ r: Rec; x: number; y: number } | null>(null);

  const years = useMemo(() => {
    const s = new Set<string>();
    Object.values(loaded.data).forEach((e) => ((e.meta.years as number[]) ?? []).forEach((y) => s.add(String(y))));
    return [...s].sort();
  }, [loaded.data]);
  const fy = year ?? years[years.length - 1] ?? null;
  const col = COLORS.find((x) => x.id === color)!;

  const recs: Rec[] = useMemo(() => {
    if (!fy) return [];
    return companies.map((c) => {
      const env = loaded.data[`/companies/${c.ticker}/metrics`];
      const get = (id: string) => {
        const cell = env?.data.metrics.find((m) => m.metric === id)?.by_year[fy];
        return cell && cell.value !== null && cell.status === "ok" ? cell.value : null;
      };
      const s = get(size);
      return {
        c,
        size: s !== null && s > 0 ? s : null,
        sizeWhy: !env ? "not loaded" : s === null ? "not reported for this company type" : s <= 0 ? "non-positive value cannot take area" : undefined,
        color: get(color),
        revenue: get("revenue"),
        roe: get(color === "roe" ? "roe" : "roe_parent") ?? get("roe"),
        growth: get("net_profit_parent_growth"),
      };
    });
  }, [companies, loaded.data, size, color, fy]);

  const plotted = recs.filter((r) => r.size !== null && (fw === "all" || r.c.framework === fw));
  const unplotted = recs.filter((r) => r.size === null && loaded.data[`/companies/${r.c.ticker}/metrics`] && (fw === "all" || r.c.framework === fw));
  const h = Math.round(Math.min(720, Math.max(380, width * 0.42)));

  const layout = useMemo(() => {
    const groups = new Map<string, Rec[]>();
    plotted.forEach((r) => groups.set(r.c.framework, [...(groups.get(r.c.framework) ?? []), r]));
    const root = hierarchy<{ name: string; rec?: Rec; children?: any[] }>({
      name: "root",
      children: [...groups.entries()].map(([g, rs]) => ({ name: g, children: rs.map((r) => ({ name: r.c.ticker, rec: r })) })),
    })
      .sum((d) => (d.rec ? (d.rec.size as number) : 0))
      .sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
    return treemap<typeof root.data>().size([width, h]).paddingInner(3).paddingOuter(3).paddingTop((n) => (n.depth === 1 ? 20 : 3)).round(true).tile(treemapSquarify)(root);
  }, [plotted, width, h]);

  // Square-root spacing keeps the common 5-30 % range distinguishable; the legend uses the same function.
  const colorAt = useMemo(() => {
    const s = scaleLinear<string>().domain([-1, 0, 1]).range([NEG, MID, POS]).interpolate(interpolateRgb).clamp(true);
    return (v: number) => s(Math.sign(v) * Math.sqrt(Math.min(Math.abs(v), col.limit) / col.limit));
  }, [col.limit]);
  const legend = useMemo(() => Array.from({ length: 11 }, (_, i) => colorAt(((i - 5) / 5) * col.limit)).join(", "), [colorAt, col.limit]);
  const onMove = (e: PointerEvent<HTMLDivElement>, r: Rec) => {
    const b = wrap.current?.getBoundingClientRect();
    if (b) setTip({ r, x: e.clientX - b.left, y: e.clientY - b.top });
  };
  const frameworks = [...new Set(companies.map((c) => c.framework))].sort();
  const total = companies.length;

  return (
    <div>
      <div className="toolbar">
        <div className="seg" role="group" aria-label="Fiscal year">
          {years.map((y) => <button key={y} className={fy === y ? "active" : ""} onClick={() => setYear(y)}>FY{y}</button>)}
        </div>
        <select className="input" value={size} onChange={(e) => setSize(e.target.value as SizeKey)} aria-label="Size metric">
          {SIZES.map((s) => <option key={s.id} value={s.id}>Size: {s.label}</option>)}
        </select>
        <select className="input" value={color} onChange={(e) => setColor(e.target.value as ColorKey)} aria-label="Colour metric">
          {COLORS.map((s) => <option key={s.id} value={s.id}>Colour: {s.label}</option>)}
        </select>
        <select className="input" value={fw} onChange={(e) => setFw(e.target.value)} aria-label="Industry framework">
          <option value="all">All industries</option>
          {frameworks.map((f) => <option key={f} value={f}>{frameworkLabel(f)}</option>)}
        </select>
      </div>

      {loaded.done < total && (
        <div style={{ marginBottom: 12 }}>
          <div className="small muted" style={{ marginBottom: 6 }}>Loading company metrics… {loaded.done} / {total}</div>
          <Bar pct={(loaded.done / total) * 100} />
        </div>
      )}

      <div ref={wrap} className="treemap" style={{ height: loaded.done >= total ? h : 120 }} onPointerLeave={() => setTip(null)}>
        {loaded.done >= total &&
          layout.children?.map((g) => (
            <div key={g.data.name} className="tm-group" style={{ left: g.x0, top: g.y0, width: g.x1 - g.x0, height: g.y1 - g.y0 }}>
              <span>{frameworkLabel(g.data.name)}</span>
            </div>
          ))}
        {loaded.done >= total &&
          layout.leaves().map((n) => {
            const r = n.data.rec!;
            const w = n.x1 - n.x0;
            const hh = n.y1 - n.y0;
            const missing = r.color === null;
            return (
              <div
                key={r.c.ticker}
                className={`tm-tile${missing ? " missing" : ""}`}
                style={{ left: n.x0, top: n.y0, width: w, height: hh, backgroundColor: missing ? undefined : colorAt(r.color as number) }}
                role="link"
                tabIndex={0}
                aria-label={`${r.c.ticker}, ${r.c.name}`}
                onPointerMove={(e) => onMove(e, r)}
                onClick={() => nav(`/company/${r.c.ticker}`)}
                onKeyDown={(e) => e.key === "Enter" && nav(`/company/${r.c.ticker}`)}
              >
                {w > 40 && hh > 24 && <b>{r.c.ticker}</b>}
                {w > 66 && hh > 42 && <span>{missing ? "no data" : fmtPct(r.color)}</span>}
              </div>
            );
          })}
        {tip && (
          <div className="tooltip" style={{ left: Math.min(tip.x + 14, width - 230), top: Math.min(tip.y + 14, h - 130) }}>
            <b>{tip.r.c.ticker} · {tip.r.c.name}</b>
            <div className="tr"><span>Industry</span><span>{frameworkLabel(tip.r.c.framework)}</span></div>
            <div className="tr"><span>Revenue FY{fy}</span><span>{tip.r.revenue === null ? "not reported" : `${fmtBn(tip.r.revenue)} bn`}</span></div>
            <div className="tr"><span>{col.id === "roe" ? "ROE (total)" : "ROE (parent)"}</span><span>{tip.r.roe === null ? "not evaluable" : fmtPct(tip.r.roe)}</span></div>
            <div className="tr"><span>Parent profit growth</span><span>{tip.r.growth === null ? "not evaluable" : fmtPct(tip.r.growth)}</span></div>
          </div>
        )}
      </div>

      <div className="row" style={{ marginTop: 12, justifyContent: "space-between", gap: 14 }}>
        <div className="row small muted" style={{ gap: 10 }}>
          <span>{col.label}:</span>
          <span>{fmtPct(-col.limit)} or lower</span>
          <div style={{ width: 150, height: 10, borderRadius: 5, background: `linear-gradient(90deg, ${legend})` }} />
          <span>{fmtPct(col.limit)} or higher</span>
          <span><i className="swatch missing" />Value missing (not zero)</span>
        </div>
        <span className="small faint">Area = {SIZES.find((s) => s.id === size)!.label.toLowerCase()} FY{fy} · fundamentals, not price moves</span>
      </div>

      {unplotted.length > 0 && loaded.done >= total && (
        <div className="small faint" style={{ marginTop: 10, lineHeight: 1.7 }}>
          Not plotted ({unplotted.length}), no usable {SIZES.find((s) => s.id === size)!.label.toLowerCase()} value:{" "}
          {unplotted.map((r) => r.c.ticker).join(" · ")}
          {[...new Set(unplotted.map((r) => r.sizeWhy).filter(Boolean))].map((w) => ` — ${w}`).join("")}
          {size === "revenue" && " — banks and other financial institutions report no comparable revenue line; switch Size to Net profit to include them."}
        </div>
      )}
    </div>
  );
}
