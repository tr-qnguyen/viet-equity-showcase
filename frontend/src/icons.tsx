import type { ReactElement } from "react";

// Industry icons drawn as simple strokes: they label sectors, they are not logos or photographs.
const S =(d: string[]) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {d.map((p, i) => <path key={i} d={p} />)}
  </svg>
);

const FRAMEWORK_ICONS: Record<string, ReactElement> = {
  bank: S(["M3 10l9-6 9 6", "M5 10v8M9.5 10v8M14.5 10v8M19 10v8", "M3 20h18"]),
  securities: S(["M4 19V9M10 19V5M16 19v-7M22 19H2", "M4 6l6-2 6 5 4-3"]),
  insurance: S(["M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z", "M9 12l2 2 4-4"]),
  manufacturing_materials: S(["M3 20V9l6 3V9l6 3V6h4v14z", "M7 16h2M12 16h2M17 16h1"]),
  real_estate: S(["M4 20V8l8-5 8 5v12z", "M9 20v-6h6v6"]),
  retail_consumer: S(["M5 8h14l-1 12H6z", "M9 8V6a3 3 0 016 0v2"]),
  technology_telecom: S(["M4 6h16v10H4z", "M9 20h6M12 16v4"]),
  utilities_energy: S(["M13 2L5 14h6l-1 8 8-12h-6z"]),
  logistics_transport: S(["M2 7h11v9H2zM13 10h4l3 3v3h-7", "M6 19a1.5 1.5 0 100-3 1.5 1.5 0 000 3zM17 19a1.5 1.5 0 100-3 1.5 1.5 0 000 3z"]),
  holding: S(["M12 4l8 4-8 4-8-4z", "M4 12l8 4 8-4M4 16l8 4 8-4"]),
};

export function FrameworkIcon({ framework }: { framework: string }) {
  return <span className="fwicon">{FRAMEWORK_ICONS[framework] ?? FRAMEWORK_ICONS.holding}</span>;
}

