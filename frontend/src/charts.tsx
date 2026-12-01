import { useId, useRef, useState, type PointerEvent } from "react";
import { scaleBand, scaleLinear, scalePoint } from "d3-scale";
import { line as d3line } from "d3-shape";

export interface Series {
  name: string;
  color: string;
  values: (number | null)[];
}

interface Props {
  categories: string[];
  series: Series[];
  fmt: (n: number | null) => string;
  tickFmt?: (n: number) => string;
  height?: number;
}

const W = 600;
const M = { l: 52, r: 10, t: 12, b: 28 };

function useHover(count: number, h: number) {
  const wrap = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const move = (e: PointerEvent<SVGRectElement>, i: number) => {
    const r = wrap.current?.getBoundingClientRect();
    if (r) setHover({ i, x: e.clientX - r.left, y: e.clientY - r.top });
  };
  void count;
  void h;
  return { wrap, hover, move, clear: () => setHover(null) };
}

function Axis({ ticks, y, fmt }: { ticks: number[]; y: (n: number) => number; fmt: (n: number) => string }) {
  return (
    <>
      {ticks.map((t) => (
        <g key={t}>
          <line className="grid-line" x1={M.l} x2={W - M.r} y1={y(t)} y2={y(t)} />
          <text className="axis" x={M.l - 8} y={y(t) + 4} textAnchor="end">{fmt(t)}</text>
        </g>
      ))}
    </>
  );
}

function Tip({ categories, series, hover, fmt }: { categories: string[]; series: Series[]; hover: { i: number; x: number; y: number }; fmt: Props["fmt"] }) {
  return (
    <div className="tooltip" style={{ left: hover.x + 14, top: Math.max(hover.y - 20, 0) }}>
      <b>{categories[hover.i]}</b>
      {series.map((s) => (
        <div className="tr" key={s.name}>
          <span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: s.color, marginRight: 6 }} />{s.name}</span>
          <span>{fmt(s.values[hover.i])}</span>
        </div>
      ))}
    </div>
  );
}

export function Legend({ series }: { series: Series[] }) {
  return (
    <div className="legend">
      {series.map((s) => <span key={s.name}><i style={{ background: s.color }} />{s.name}</span>)}
    </div>
  );
}

export function BarChart({ categories, series, fmt, tickFmt, height = 230 }: Props) {
  const { wrap, hover, move, clear } = useHover(categories.length, height);
  const uid = useId().replace(/:/g, "");
  const all = series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  if (all.length === 0) return <div className="empty">No values stored for this chart.</div>;
  const lo = Math.min(0, ...all);
  const hi = Math.max(0, ...all);
  const y = scaleLinear().domain([lo, hi === lo ? lo + 1 : hi]).nice(4).range([height - M.b, M.t]);
  const x0 = scaleBand<string>().domain(categories).range([M.l, W - M.r]).paddingInner(0.28).paddingOuter(0.12);
  const x1 = scaleBand<string>().domain(series.map((s) => s.name)).range([0, x0.bandwidth()]).padding(0.12);
  return (
    <div ref={wrap} style={{ position: "relative" }}>
      <svg className="chart" viewBox={`0 0 ${W} ${height}`} role="img" aria-label="Bar chart">
        <defs>
          {series.map((s, k) => (
            <linearGradient key={s.name} id={`bg${uid}${k}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={s.color} stopOpacity="1" />
              <stop offset="100%" stopColor={s.color} stopOpacity="0.45" />
            </linearGradient>
          ))}
        </defs>
        <Axis ticks={y.ticks(4)} y={y} fmt={tickFmt ?? ((n) => fmt(n))} />
        {categories.map((c, i) => (
          <g key={c}>
            {hover?.i === i && <rect className="hot" x={x0(c)! - 6} y={M.t} width={x0.bandwidth() + 12} height={height - M.b - M.t} rx="6" />}
            {series.map((s, k) => {
              const v = s.values[i];
              const bx = x0(c)! + x1(s.name)!;
              if (v === null) return <text key={s.name} className="axis" x={bx + x1.bandwidth() / 2} y={y(0) - 4} textAnchor="middle">n/a</text>;
              const top = Math.min(y(v), y(0));
              return <rect key={s.name} className="bar-rect" x={bx} y={top} width={x1.bandwidth()} height={Math.max(1, Math.abs(y(v) - y(0)))} rx="3" fill={`url(#bg${uid}${k})`} style={{ animationDelay: `${i * 70 + k * 40}ms` }} />;
            })}
            <text className="axis" x={x0(c)! + x0.bandwidth() / 2} y={height - 8} textAnchor="middle">{c}</text>
            <rect className="hit" x={x0(c)! - 6} y={M.t} width={x0.bandwidth() + 12} height={height - M.b - M.t} onPointerMove={(e) => move(e, i)} onPointerLeave={clear} />
          </g>
        ))}
        <line className="grid-line" x1={M.l} x2={W - M.r} y1={y(0)} y2={y(0)} style={{ stroke: "var(--bd-strong)" }} />
      </svg>
      {hover && <Tip categories={categories} series={series} hover={hover} fmt={fmt} />}
    </div>
  );
}

export function LineChart({ categories, series, fmt, tickFmt, height = 230 }: Props) {
  const { wrap, hover, move, clear } = useHover(categories.length, height);
  const all = series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  if (all.length === 0) return <div className="empty">No values stored for this chart.</div>;
  const lo = Math.min(0, ...all);
  const hi = Math.max(0, ...all);
  const y = scaleLinear().domain([lo, hi === lo ? lo + 1 : hi]).nice(4).range([height - M.b, M.t]);
  const x = scalePoint<string>().domain(categories).range([M.l + 24, W - M.r - 24]);
  return (
    <div ref={wrap} style={{ position: "relative" }}>
      <svg className="chart" viewBox={`0 0 ${W} ${height}`} role="img" aria-label="Line chart">
        <Axis ticks={y.ticks(4)} y={y} fmt={tickFmt ?? ((n) => fmt(n))} />
        {categories.map((c, i) => (
          <g key={c}>
            {hover?.i === i && <rect className="hot" x={x(c)! - 28} y={M.t} width={56} height={height - M.b - M.t} rx="6" />}
            <text className="axis" x={x(c)!} y={height - 8} textAnchor="middle">{c}</text>
            <rect className="hit" x={x(c)! - 28} y={M.t} width={56} height={height - M.b - M.t} onPointerMove={(e) => move(e, i)} onPointerLeave={clear} />
          </g>
        ))}
        {series.map((s) => {
          const gen = d3line<number | null>().defined((v) => v !== null).x((_, i) => x(categories[i])!).y((v) => y(v as number));
          const d = gen(s.values) ?? "";
          return (
            <g key={s.name}>
              <path className="line-path" d={d} fill="none" stroke={s.color} strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
              {s.values.map((v, i) => v === null ? null : <circle key={i} cx={x(categories[i])!} cy={y(v)} r={hover?.i === i ? 5 : 3.2} fill={s.color} style={{ transition: "r 120ms" }} />)}
            </g>
          );
        })}
      </svg>
      {hover && <Tip categories={categories} series={series} hover={hover} fmt={fmt} />}
    </div>
  );
}


/* ---------- Ranked horizontal bars (diverging around zero; very large values are clipped and marked) ---------- */
export function RankBars({ items, fmt, clampAt }: { items: { label: string; value: number }[]; fmt: (n: number) => string; clampAt: number }) {
  const uid = useId().replace(/:/g, "");
  const RW = 440;
  const rowH = 24;
  const labelW = 46;
  const valueW = 78;
  const x = scaleLinear().domain([-clampAt, clampAt]).range([labelW, RW - valueW]).clamp(true);
  const h = items.length * rowH + 4;
  return (
    <svg className="chart" viewBox={`0 0 ${RW} ${h}`} role="img" aria-label="Ranked bars">
      <defs>
        <linearGradient id={`ru${uid}`} x1="0" x2="1"><stop offset="0" stopColor="#10b981" stopOpacity="0.55" /><stop offset="1" stopColor="#34d399" /></linearGradient>
        <linearGradient id={`rd${uid}`} x1="1" x2="0"><stop offset="0" stopColor="#ef4444" stopOpacity="0.55" /><stop offset="1" stopColor="#fb7185" /></linearGradient>
      </defs>
      <line className="grid-line" x1={x(0)} x2={x(0)} y1={0} y2={h} style={{ stroke: "var(--bd-strong)" }} />
      {items.map((it, i) => {
        const y = i * rowH + 2;
        const x0 = x(0);
        const x1 = x(it.value);
        const clipped = Math.abs(it.value) > clampAt;
        return (
          <g key={it.label}>
            <text className="axis" x={0} y={y + 14} style={{ fill: "var(--tx2)", fontWeight: 600 }}>{it.label}</text>
            <rect className="bar-rect" x={Math.min(x0, x1)} y={y + 4} width={Math.max(2, Math.abs(x1 - x0))} height={13} rx={4} fill={`url(#${it.value >= 0 ? "ru" : "rd"}${uid})`} style={{ transformOrigin: it.value >= 0 ? "left" : "right", animationDelay: `${i * 35}ms` }} />
            <text className="axis" x={RW} y={y + 14} textAnchor="end" style={{ fill: it.value >= 0 ? "var(--up)" : "var(--dn)", fontWeight: 700 }}>{clipped ? "› " : ""}{fmt(it.value)}</text>
          </g>
        );
      })}
    </svg>
  );
}

/* ---------- Scatter: one coloured dot per company ---------- */
export interface Dot {
  id: string;
  label: string;
  title: string;
  x: number;
  y: number;
  color: string;
}
const SW = 600;
const SM = { l: 50, r: 14, t: 26, b: 32 };
export function Scatter({ dots, xFmt, yFmt, xName, yName, onPick, height = 240 }: { dots: Dot[]; xFmt: (n: number) => string; yFmt: (n: number) => string; xName: string; yName: string; onPick: (id: string) => void; height?: number }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ d: Dot; x: number; y: number } | null>(null);
  if (dots.length === 0) return <div className="empty">No values stored for this chart.</div>;
  const xs = dots.map((d) => d.x);
  const ys = dots.map((d) => d.y);
  const x = scaleLinear().domain([Math.min(0, ...xs), Math.max(...xs)]).nice(5).range([SM.l, SW - SM.r]);
  const y = scaleLinear().domain([Math.min(0, ...ys), Math.max(...ys)]).nice(4).range([height - SM.b, SM.t]);
  return (
    <div ref={wrap} style={{ position: "relative" }}>
      <svg className="chart" viewBox={`0 0 ${SW} ${height}`} role="img" aria-label={`${yName} against ${xName}`}>
        {y.ticks(4).map((t) => (
          <g key={`y${t}`}><line className="grid-line" x1={SM.l} x2={SW - SM.r} y1={y(t)} y2={y(t)} /><text className="axis" x={SM.l - 8} y={y(t) + 4} textAnchor="end">{yFmt(t)}</text></g>
        ))}
        {x.ticks(5).map((t) => (
          <g key={`x${t}`}><line className="grid-line" x1={x(t)} x2={x(t)} y1={SM.t} y2={height - SM.b} style={{ opacity: 0.5 }} /><text className="axis" x={x(t)} y={height - 12} textAnchor="middle">{xFmt(t)}</text></g>
        ))}
        <text className="axis" x={SW - SM.r} y={height - 1} textAnchor="end" style={{ fill: "var(--tx2)" }}>{xName} →</text>
        <text className="axis" x={SM.l - 40} y={11} style={{ fill: "var(--tx2)" }}>↑ {yName}</text>
        {dots.map((d, i) => (
          <circle
            key={d.id}
            className="dot"
            cx={x(d.x)}
            cy={y(d.y)}
            r={hover?.d.id === d.id ? 8 : 5.5}
            fill={d.color}
            fillOpacity={0.85}
            stroke={d.color}
            strokeOpacity={0.4}
            strokeWidth={4}
            style={{ cursor: "pointer", animationDelay: `${i * 12}ms` }}
            onPointerMove={(e) => {
              const r = wrap.current?.getBoundingClientRect();
              if (r) setHover({ d, x: e.clientX - r.left, y: e.clientY - r.top });
            }}
            onPointerLeave={() => setHover(null)}
            onClick={() => onPick(d.id)}
          />
        ))}
      </svg>
      {hover && (
        <div className="tooltip" style={{ left: hover.x + 14, top: Math.max(hover.y - 24, 0) }}>
          <b>{hover.d.title}</b>
          <div className="tr"><span>{xName}</span><span>{xFmt(hover.d.x)}</span></div>
          <div className="tr"><span>{yName}</span><span>{yFmt(hover.d.y)}</span></div>
        </div>
      )}
    </div>
  );
}
