import { useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent } from "react";
import { geoMercator, geoPath } from "d3-geo";
import { scaleLinear } from "d3-scale";
import type { Feature, FeatureCollection, Geometry } from "geojson";

export interface RegionProps {
  code: string;
  name: string;
  kind: "province" | "city" | "archipelago";
  parent?: string;
  parentName?: string;
}
export type Region = Feature<Geometry, RegionProps>;

// d3-geo reads polygons on a sphere: exterior rings must run clockwise, holes counter-clockwise. Only ring direction is changed, never a coordinate.
function area(ring: number[][]): number {
  let s = 0;
  for (let i = 0, n = ring.length - 1; i < n; i++) s += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1];
  return s / 2;
}
function rewind(g: Geometry): Geometry {
  if (g.type !== "MultiPolygon" && g.type !== "Polygon") return g;
  const fix = (rings: number[][][]) => rings.map((r, i) => ((i === 0 ? area(r) > 0 : area(r) < 0) ? [...r].reverse() : r));
  return g.type === "Polygon" ? { ...g, coordinates: fix(g.coordinates) } : { ...g, coordinates: g.coordinates.map(fix) };
}

let cache: Promise<FeatureCollection<Geometry, RegionProps>> | null = null;
export function loadRegions() {
  cache ??= fetch(`${import.meta.env.BASE_URL}data/vn-provinces.json`)
    .then((r) => {
      if (!r.ok) throw new Error(`map data HTTP ${r.status}`);
      return r.json() as Promise<FeatureCollection<Geometry, RegionProps>>;
    })
    .then((fc) => ({ ...fc, features: fc.features.map((f) => ({ ...f, geometry: rewind(f.geometry) })) }));
  return cache;
}

export function regionTitle(p: RegionProps): string {
  if (p.kind === "archipelago") return `Quần đảo ${p.name}`;
  return `${p.kind === "city" ? "Thành phố" : "Tỉnh"} ${p.name}`;
}

interface T { k: number; x: number; y: number }
const MIN_K = 1;
const MAX_K = 14;

interface Props {
  regions: FeatureCollection<Geometry, RegionProps>;
  selected: string | null;
  onSelect: (code: string | null) => void;
  /** Verified record counts per region code; regions without a value stay neutral. */
  values?: Record<string, number>;
  /** Tooltip wording for a count, e.g. (n) => `${n} sites listed`. */
  describe?: (n: number | undefined) => string;
}

function useSize(ref: React.RefObject<HTMLDivElement | null>) {
  const [s, setS] = useState({ w: 700, h: 700, measured: false });
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([e]) => setS({ w: Math.max(300, Math.floor(e.contentRect.width)), h: Math.max(300, Math.floor(e.contentRect.height)), measured: true }));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, [ref]);
  return s;
}

function Inset({ f, w, h, caption, selected, onSelect, cls }: { f: Region; w: number; h: number; caption: string; selected: boolean; onSelect: () => void; cls: string }) {
  const d = useMemo(() => {
    const proj = geoMercator().fitExtent([[8, 8], [w - 8, h - 8]], f);
    return geoPath(proj)(f) ?? "";
  }, [f, w, h]);
  return (
    <div className={`inset ${cls}`}>
      <div className="cap">{caption}</div>
      <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} onClick={onSelect} role="button" aria-label={caption}>
        <rect width={w} height={h} rx="6" fill="transparent" />
        <path className={`prov${selected ? " sel" : ""}`} d={d} />
      </svg>
    </div>
  );
}

export default function VietnamMap({ regions, selected, onSelect, values, describe }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const { w, h, measured } = useSize(box);
  const [t, setT] = useState<T>({ k: 1, x: 0, y: 0 });
  const [drag, setDrag] = useState(false);
  const [hover, setHover] = useState<{ f: Region; x: number; y: number } | null>(null);
  const moved = useRef(false);
  const last = useRef({ x: 0, y: 0 });
  const tRef = useRef(t);
  tRef.current = t;

  const mainland = useMemo(() => ({ ...regions, features: regions.features.filter((f) => f.properties.kind !== "archipelago") }) as FeatureCollection<Geometry, RegionProps>, [regions]);
  const islands = regions.features.filter((f) => f.properties.kind === "archipelago");
  const projection = useMemo(() => geoMercator().fitExtent([[24, 24], [w - 24, h - 24]], mainland), [mainland, w, h]);
  const path = useMemo(() => geoPath(projection), [projection]);
  // Share of accent mixed into the fill: 35 % for one record up to 90 % for the largest count.
  const share = useMemo(() => {
    const max = Math.max(0, ...Object.values(values ?? {}));
    return max > 0 ? scaleLinear().domain([1, Math.max(2, max)]).range([35, 90]).clamp(true) : null;
  }, [values]);

  const zoomAt = (px: number, py: number, factor: number) =>
    setT((c) => {
      const k = Math.min(MAX_K, Math.max(MIN_K, c.k * factor));
      const r = k / c.k;
      return k === MIN_K ? { k, x: 0, y: 0 } : { k, x: px - (px - c.x) * r, y: py - (py - c.y) * r };
    });

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      zoomAt(e.clientX - r.left, e.clientY - r.top, e.deltaY < 0 ? 1.18 : 1 / 1.18);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const fitTo = (f: Region) => {
    const [[x0, y0], [x1, y1]] = path.bounds(f);
    const k = Math.min(MAX_K, 0.78 * Math.min(w / (x1 - x0), h / (y1 - y0)));
    setT({ k, x: w / 2 - (k * (x0 + x1)) / 2, y: h / 2 - (k * (y0 + y1)) / 2 });
  };

  useEffect(() => {
    if (!selected || !measured) return;
    const f = mainland.features.find((x) => x.properties.code === selected);
    if (f) fitTo(f);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected, measured]);

  const down = (e: RPointerEvent<SVGSVGElement>) => {
    (e.currentTarget as Element).setPointerCapture(e.pointerId);
    moved.current = false;
    last.current = { x: e.clientX, y: e.clientY };
    setDrag(true);
  };
  const move = (e: RPointerEvent<SVGSVGElement>) => {
    const r = box.current!.getBoundingClientRect();
    if (drag) {
      const dx = e.clientX - last.current.x;
      const dy = e.clientY - last.current.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) moved.current = true;
      last.current = { x: e.clientX, y: e.clientY };
      setT((c) => ({ ...c, x: c.x + dx, y: c.y + dy }));
      setHover(null);
    } else if (hover) {
      setHover({ ...hover, x: e.clientX - r.left, y: e.clientY - r.top });
    }
  };
  const enter = (f: Region, e: RPointerEvent) => {
    const r = box.current!.getBoundingClientRect();
    if (!drag) setHover({ f, x: e.clientX - r.left, y: e.clientY - r.top });
  };
  const click = (f: Region) => {
    if (moved.current) return;
    onSelect(selected === f.properties.code ? null : f.properties.code);
  };
  const reset = () => {
    setT({ k: 1, x: 0, y: 0 });
    onSelect(null);
  };

  const hs = islands.find((f) => f.properties.code === "hoang-sa");
  const ts = islands.find((f) => f.properties.code === "truong-sa");

  return (
    <div ref={box} className="mapstage">
      <svg className={`map${drag ? " drag" : ""}`} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="xMidYMid meet" onPointerDown={down} onPointerMove={move} onPointerUp={() => setDrag(false)} onPointerCancel={() => setDrag(false)} onPointerLeave={() => setHover(null)} role="img" aria-label="Map of Vietnam with 34 province-level units">
        <g className="pan" style={{ transform: `translate(${t.x}px, ${t.y}px) scale(${t.k})`, transformOrigin: "0 0" }}>
          {mainland.features.map((f) => {
            const code = f.properties.code;
            const v = values?.[code];
            return (
              <path
                key={code}
                className={`prov${selected === code ? " sel" : ""}${v ? " lit" : ""}`}
                d={path(f) ?? ""}
                style={share && v ? { fill: `color-mix(in srgb, var(--ac) ${share(v).toFixed(0)}%, var(--map-fill))` } : undefined}
                onPointerEnter={(e) => enter(f, e)}
                onPointerLeave={() => setHover(null)}
                onClick={() => click(f)}
              />
            );
          })}
          {t.k >= 2.4 &&
            mainland.features.map((f) => {
              const [cx, cy] = path.centroid(f);
              return Number.isFinite(cx) ? <text key={f.properties.code} className="maplabel" x={cx} y={cy} style={{ fontSize: 11 / t.k, strokeWidth: 3 / t.k }}>{f.properties.name}</text> : null;
            })}
          {values &&
            mainland.features.map((f) => {
              const v = values[f.properties.code];
              const [cx, cy] = path.centroid(f);
              return v && Number.isFinite(cx) ? <text key={`n${f.properties.code}`} className="mapcount" x={cx} y={cy + (t.k >= 2.4 ? 14 / t.k : 4 / t.k)} style={{ fontSize: 13 / t.k, strokeWidth: 3 / t.k }}>{v}</text> : null;
            })}
        </g>
      </svg>

      <div className="mapctl">
        <button aria-label="Zoom in" onClick={() => zoomAt(w / 2, h / 2, 1.5)}>+</button>
        <button aria-label="Zoom out" onClick={() => zoomAt(w / 2, h / 2, 1 / 1.5)}>−</button>
        <button aria-label="Reset view" onClick={reset} style={{ fontSize: 13 }}>⟲</button>
      </div>

      {hs && <Inset f={hs} w={150} h={120} caption="Quần đảo Hoàng Sa · Đà Nẵng" selected={selected === "hoang-sa"} onSelect={() => onSelect(selected === "hoang-sa" ? null : "hoang-sa")} cls="hs" />}
      {ts && <Inset f={ts} w={230} h={124} caption="Quần đảo Trường Sa · Khánh Hòa" selected={selected === "truong-sa"} onSelect={() => onSelect(selected === "truong-sa" ? null : "truong-sa")} cls="ts" />}

      {hover && (
        <div className="tooltip" style={{ left: Math.min(hover.x + 14, w - 220), top: Math.min(hover.y + 14, h - 80) }}>
          <b>{regionTitle(hover.f.properties)}</b>
          <div className="tr"><span>{describe ? describe(values?.[hover.f.properties.code]) : "no location data"}</span></div>
        </div>
      )}
      <div className="attrib">Boundaries: sapnhap.bando.com.vn via thanglequoc/vietnamese-provinces-database (MIT) · simplified for display</div>
    </div>
  );
}
