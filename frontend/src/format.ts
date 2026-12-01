// Display helpers only. Every ratio, growth and score is computed by the Python backend; here values are just converted to display units.

const nf = (digits: number) => new Intl.NumberFormat("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const DASH = "—";

/** VND (as stored) -> billions of VND for display. */
export function fmtBn(v: number | null | undefined): string {
  return v === null || v === undefined ? DASH : nf(1).format(v / 1e9);
}
export function fmtPct(v: number | null | undefined): string {
  return v === null || v === undefined ? DASH : `${nf(1).format(v * 100)}%`;
}
export function fmtMult(v: number | null | undefined): string {
  return v === null || v === undefined ? DASH : `${nf(2).format(v)}×`;
}
export function fmtScore(v: number | null | undefined): string {
  return v === null || v === undefined ? DASH : nf(2).format(v);
}
export function fmtInt(v: number | null | undefined): string {
  return v === null || v === undefined ? DASH : nf(0).format(v);
}

export type MetricKind = "bn" | "pct" | "mult" | "score" | "int";
export interface MetricMeta {
  label: string;
  kind: MetricKind;
  /** Definition text taken from the project's documented engine rules; absent when none is published. */
  how?: string;
}

export const METRICS: Record<string, MetricMeta> = {
  revenue: { label: "Net revenue", kind: "bn" },
  revenue_growth: { label: "Revenue growth", kind: "pct" },
  net_profit: { label: "Net profit (total)", kind: "bn" },
  net_profit_growth: { label: "Net profit growth", kind: "pct" },
  net_profit_parent: { label: "Net profit (parent)", kind: "bn" },
  net_profit_parent_growth: { label: "Parent profit growth", kind: "pct" },
  gross_margin: { label: "Gross margin", kind: "pct" },
  operating_margin: { label: "Operating margin", kind: "pct" },
  net_margin: {
    label: "Net margin",
    kind: "pct",
    how: "Total net profit after tax ÷ net sales.",
  },
  roe: {
    label: "ROE (total basis, legacy)",
    kind: "pct",
    how: "Legacy ROE on total profit. Uses a year-end equity fallback only when no prior year exists. Prefer ROE (parent).",
  },
  roe_parent: {
    label: "ROE (parent)",
    kind: "pct",
    how: "Parent net profit ÷ average parent equity, where average = (opening + closing) ÷ 2 and parent equity = owners' equity − minority interests. No fallback to closing equity; missing inputs give NOT_EVALUABLE with a reason. For separate statements: total profit ÷ average owners' equity.",
  },
  roa: {
    label: "ROA",
    kind: "pct",
    how: "Total net profit after tax ÷ average total assets (strict average of opening and closing).",
  },
  debt_to_equity: {
    label: "Debt / equity",
    kind: "mult",
    how: "Total liabilities ÷ owners' equity. The project screener limit is 2.0×.",
  },
  current_ratio: { label: "Current ratio", kind: "mult" },
  altman_z_score: {
    label: "Altman Z″-score",
    kind: "score",
    how: "Altman Z″ (non-manufacturer variant) computed by the calculation engine; financial institutions are not scored.",
  },
  piotroski_f_score: { label: "Piotroski F-score", kind: "int", how: "Nine-point Piotroski score computed by the calculation engine (0 = weakest, 9 = strongest)." },
  operating_cash_flow: { label: "Operating cash flow", kind: "bn" },
  free_cash_flow: { label: "Free cash flow", kind: "bn" },
};

export function metricLabel(id: string): string {
  return METRICS[id]?.label ?? id.replace(/_/g, " ");
}

export function fmtMetric(id: string, v: number | null | undefined): string {
  const kind = METRICS[id]?.kind ?? "score";
  return kind === "bn" ? fmtBn(v) : kind === "pct" ? fmtPct(v) : kind === "mult" ? fmtMult(v) : kind === "int" ? fmtInt(v) : fmtScore(v);
}

export const FRAMEWORKS: Record<string, string> = {
  bank: "Banks",
  securities: "Securities",
  insurance: "Insurance",
  manufacturing_materials: "Manufacturing & materials",
  real_estate: "Real estate",
  retail_consumer: "Retail & consumer",
  technology_telecom: "Technology & telecom",
  utilities_energy: "Utilities & energy",
  logistics_transport: "Logistics & transport",
  holding: "Conglomerates & holding",
};
const SHORT: Record<string, string> = { bank: "Banks", securities: "Securities", insurance: "Insurance", manufacturing_materials: "Materials", real_estate: "Real estate", retail_consumer: "Retail", technology_telecom: "Tech & telecom", utilities_energy: "Energy", logistics_transport: "Logistics", holding: "Conglomerates" };
export function frameworkShort(f: string): string {
  return SHORT[f] ?? frameworkLabel(f);
}
export function frameworkLabel(f: string): string {
  return FRAMEWORKS[f] ?? f.replace(/_/g, " ");
}

export interface ChipSpec {
  cls: string;
  label: string;
  dashed?: boolean;
}

/** One place that decides how a backend status looks. Provenance colours never share hues with price colours. */
export function chipFor(raw: string | null | undefined): ChipSpec {
  const s = (raw ?? "UNKNOWN").toString();
  const k = s.toUpperCase();
  if (["OK", "VERIFIED", "PASS", "SCOPE_VERIFIED", "PERIOD_VERIFIED", "CONSOLIDATED", "ANNUAL", "VISUALLY_VERIFIED", "IDENTITY_VERIFIED", "TEXT_LAYER_VERIFIED", "VERIFIED_IN_PROFILE", "COMPANY_CONFIRMED", "OFFICIAL_DOCUMENT"].includes(k))
    return { cls: "c-ok", label: s.replace(/_/g, " ") };
  if (["PARTIAL", "UNVERIFIED", "SCOPE_UNVERIFIED", "EXTRACTED_UNVERIFIED", "STORED"].includes(k)) return { cls: "c-warn", label: s.replace(/_/g, " "), dashed: true };
  if (["NEEDS_HUMAN_REVIEW", "MISMATCH", "FAIL", "WARNING", "NEEDS_REVIEW"].includes(k)) return { cls: "c-review", label: s.replace(/_/g, " ") };
  if (["BLOCKED", "ERROR"].includes(k)) return { cls: "c-bad", label: s };
  if (k.startsWith("AI")) return { cls: "c-ai", label: s.replace(/_/g, " "), dashed: true };
  return { cls: "c-off", label: s.replace(/_/g, " ") };
}

export const DOMAIN_LABELS: Record<string, string> = {
  financial_annual: "Annual statements",
  reporting_scope: "Reporting scope",
  financial_interim: "Interim statements",
  company_profile: "Company profile",
  industry: "Industry",
  peers: "Peers",
  relationships: "Relationships",
  news: "News",
  developments: "Developments",
  ai_analysis: "Financial insights",
  market_data: "Market data",
};

const FW_COLORS: Record<string, string> = {
  bank: "#60a5fa", securities: "#a78bfa", insurance: "#2dd4bf", manufacturing_materials: "#fb923c", real_estate: "#f472b6",
  retail_consumer: "#fbbf24", technology_telecom: "#22d3ee", utilities_energy: "#f87171", logistics_transport: "#34d399", holding: "#e879f9",
};
export function frameworkColor(f: string): string {
  return FW_COLORS[f] ?? "#94a3b8";
}
