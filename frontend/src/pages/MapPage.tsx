import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import type { FeatureCollection, Geometry } from "geojson";
import IndustryMap from "../IndustryMap";
import VietnamMap, { loadRegions, regionTitle, type RegionProps } from "../VietnamMap";
import { useApi } from "../api";
import { SkeletonRows, StatusChip } from "../ui";

interface Facility { name: string; type: string; province_as_printed: string; unit_code: string; page: number; quote: string }
interface FacilityCompany {
  ticker: string;
  status: string;
  scope?: string;
  reason?: string;
  document?: { file: string; url: string | null; provenance_note?: string };
  facilities: Facility[];
}
interface FacilityData {
  years: number[];
  companies: FacilityCompany[];
  units: Record<string, { total: number; by_type: Record<string, number>; by_ticker: Record<string, number> }>;
  not_reviewed: string[];
}

const TYPE_LABEL: Record<string, string> = {
  factory: "Factory", farm: "Farm", mine: "Mine", refinery: "Refinery", power_plant: "Power plant", processing_plant: "Processing plant",
  port: "Port", depot: "Warehouse / depot", hotel: "Hotel", shopping_mall: "Shopping mall", industrial_park: "Industrial park",
  airport: "Airport", branch: "Branch", subsidiary: "Subsidiary office", other: "Other",
};
const records = (n: number) => `${n} ${n === 1 ? "record" : "records"}`;

export default function MapPage() {
  const [regions, setRegions] = useState<FeatureCollection<Geometry, RegionProps> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  const [selected, setSelected] = useState<string | null>(params.get("unit"));
  const ticker = params.get("ticker") ?? "";
  const year = params.get("year") ?? "";
  const state = useApi<FacilityData>(`/facilities?${new URLSearchParams({ ...(year && { year }), ...(ticker && { ticker }) })}`);
  const all = useApi<FacilityData>(year ? `/facilities?year=${year}` : "/facilities");   // the company list for the selector
  const data = state.env?.data;

  useEffect(() => {
    loadRegions().then(setRegions).catch((e: Error) => setError(e.message));
  }, []);

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const values = useMemo(() => Object.fromEntries(Object.entries(data?.units ?? {}).map(([code, u]) => [code, u.total])), [data]);
  const sel = regions?.features.find((f) => f.properties.code === selected)?.properties;
  const here = useMemo(
    () => (data?.companies ?? []).map((c) => ({ ...c, facilities: c.facilities.filter((f) => f.unit_code === selected) })).filter((c) => c.facilities.length),
    [data, selected],
  );
  const total = Object.values(values).reduce((a, b) => a + b, 0);
  const lit = Object.keys(values).length;
  const listed = all.env?.data.companies ?? [];

  return (
    <>
      <IndustryMap />

      <div className="pagehead" style={{ marginTop: 44 }}>
        <div>
          <h2>Vietnam map</h2>
          <p className="sub">
            Sites and offices that each company lists in its annual report, placed on the 34 current province-level units.
            A province lights up when at least one listed record is there; the number is the count of records.
          </p>
        </div>
        <div className="row"><StatusChip value={state.env?.status ?? "MISSING"} label={state.env?.status === "PARTIAL" ? "PARTIAL COVERAGE" : undefined} /></div>
      </div>

      <div className="toolbar">
        <select className="input" value={ticker} onChange={(e) => set("ticker", e.target.value)} aria-label="Company">
          <option value="">All listed companies</option>
          {listed.map((c) => <option key={c.ticker} value={c.ticker}>{c.ticker}</option>)}
        </select>
        <select className="input" value={year || String(state.env?.meta.fiscal_year ?? "")} onChange={(e) => set("year", e.target.value)} aria-label="Fiscal year">
          {(data?.years ?? []).map((y) => <option key={y} value={y}>FY{y}</option>)}
        </select>
        <span className="small muted">
          {data ? `${records(total)} in ${lit} of 34 units` : state.loading ? "Loading…" : ""}
          {data && data.years.length < 2 && " · one year so far: changes between years appear once the next annual report is added"}
        </span>
      </div>

      {state.error && <div className="callout err">Could not load the facility data: {state.error}</div>}

      <div className="ws">
        <div className="span-9" style={{ minWidth: 0 }}>
          {error && <div className="callout err">Could not load the map data: {error}</div>}
          {!regions && !error && <div className="panel"><SkeletonRows rows={8} /></div>}
          {regions && (
            <VietnamMap regions={regions} selected={selected} onSelect={setSelected} values={values}
              describe={(n) => (n ? records(n) : "no listed record")} />
          )}
        </div>

        <div className="stack span-3" style={{ minWidth: 0 }}>
          <div className="panel">
            <div className="cardhead"><h3>{sel ? regionTitle(sel) : "Select a province"}</h3></div>
            {!sel && <p className="muted" style={{ lineHeight: 1.7 }}>Click a province to see the records listed there, each with its page in the annual report.</p>}
            {sel && here.length === 0 && <p className="muted">No listed record in this unit{ticker ? ` for ${ticker}` : ""}.</p>}
            {here.map((c) => (
              <div key={c.ticker} style={{ marginBottom: 14 }}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <Link to={`/company/${c.ticker}`}><b>{c.ticker}</b></Link>
                  <span className="small faint">{records(c.facilities.length)}</span>
                </div>
                <ul className="factlist">
                  {c.facilities.map((f, i) => (
                    <li key={i} title={f.quote}>
                      <div>{f.name}</div>
                      <div className="small faint">{TYPE_LABEL[f.type] ?? f.type} · p.{f.page} · printed “{f.province_as_printed}”</div>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>

          <div className="panel">
            <div className="cardhead"><h3>Coverage</h3></div>
            {(ticker ? data?.companies ?? [] : listed).map((c) => (
              <div key={c.ticker} style={{ marginBottom: 12 }}>
                <div className="row" style={{ gap: 8 }}><b>{c.ticker}</b><StatusChip value={c.status} /><span className="small faint">{records(c.facilities.length)}</span></div>
                <p className="small muted" style={{ lineHeight: 1.6, marginTop: 4 }}>{c.scope ?? c.reason}</p>
                {c.document && (
                  <div className="small faint">
                    {c.document.url ? <a href={c.document.url} target="_blank" rel="noreferrer noopener">{c.document.file}</a> : c.document.file}
                    {!c.document.url && c.document.provenance_note && ` · ${c.document.provenance_note}`}
                  </div>
                )}
              </div>
            ))}
            {data && !ticker && <p className="small faint" style={{ lineHeight: 1.6 }}>Not reviewed yet: {data.not_reviewed.length} of 50 companies.</p>}
          </div>

          <div className="panel">
            <div className="cardhead"><h3>Method</h3></div>
            <p className="small muted" style={{ lineHeight: 1.7 }}>{state.env?.meta.method}</p>
            <p className="small faint" style={{ lineHeight: 1.7, marginTop: 8 }}>
              Provinces named before the July 2025 merger are mapped by {state.env?.meta.province_mapping?.source ?? "Resolution 202/2025/QH15"}.
              Boundaries are simplified for display; Hoàng Sa (Đà Nẵng) and Trường Sa (Khánh Hòa) are shown in insets.
            </p>
          </div>
        </div>
      </div>
    </>
  );
}
