import { useEffect, useState } from "react";
import { STATIC, STATIC_MISSING, staticUrl } from "./staticDemo";

export type Status = "OK" | "PARTIAL" | "MISSING" | "NOT_AVAILABLE" | "BLOCKED";

export interface Envelope<T> {
  status: Status;
  data: T;
  meta: Record<string, any>;
  notes: string[];
}

export interface Company {
  ticker: string;
  name: string;
  exchange: string;
  framework: string;
  financial_institution: boolean;
  sector: string | null;
  sub_industry: string | null;
}

export interface CoverageRow {
  ticker: string;
  domains: Record<string, string>;
}

export interface YearCell {
  value: number | null;
  status: string;
  reason?: string | null;
}

export interface Metric {
  metric: string;
  section: string;
  unit: string;
  origin: string;
  by_year: Record<string, YearCell>;
}

export interface MetricsData {
  metrics: Metric[];
  sector_metrics: { status: string; reason?: string | null; by_year: Record<string, Record<string, any>> };
  data_quality: Record<string, number>;
}

const BASE = "/api/v1";
const cache = new Map<string, Promise<Envelope<any>>>();

export function get<T>(path: string): Promise<Envelope<T>> {
  let hit = cache.get(path);
  if (!hit) {
    hit = fetch(STATIC ? staticUrl(path) : BASE + path).then(async (r) => {
      if (STATIC && !r.ok) throw new Error(STATIC_MISSING);
      if (r.status === 401 && r.headers.get("content-type")?.includes("json")) {
        // the beta gateway answers 401 when the session ended: back to sign-in, then return to this page
        location.assign("/welcome?next=" + encodeURIComponent(location.pathname + location.search));
        return new Promise<never>(() => {});
      }
      const body = await r.json().catch(() => null);
      if (!r.ok) throw new Error(body?.error?.message ?? `HTTP ${r.status}`);
      return body as Envelope<T>;
    });
    hit.catch(() => cache.delete(path));
    cache.set(path, hit);
  }
  return hit as Promise<Envelope<T>>;
}

export interface ApiState<T> {
  env: Envelope<T> | null;
  loading: boolean;
  error: string | null;
}

export function useApi<T>(path: string | null): ApiState<T> {
  const [state, setState] = useState<ApiState<T>>({ env: null, loading: path !== null, error: null });
  useEffect(() => {
    if (path === null) {
      setState({ env: null, loading: false, error: null });
      return;
    }
    let live = true;
    setState({ env: null, loading: true, error: null });
    get<T>(path)
      .then((env) => live && setState({ env, loading: false, error: null }))
      .catch((e: Error) => live && setState({ env: null, loading: false, error: e.message }));
    return () => {
      live = false;
    };
  }, [path]);
  return state;
}

/** Loads many endpoints with a small concurrency limit and reports progress while they arrive. */
export function useMany<T>(paths: string[], concurrency = 5): { data: Record<string, Envelope<T>>; done: number; failed: number } {
  const key = paths.join("|");
  const [state, setState] = useState<{ data: Record<string, Envelope<T>>; done: number; failed: number }>({ data: {}, done: 0, failed: 0 });
  useEffect(() => {
    let live = true;
    let next = 0;
    setState({ data: {}, done: 0, failed: 0 });
    const worker = async () => {
      while (live && next < paths.length) {
        const path = paths[next++];
        try {
          const env = await get<T>(path);
          if (live) setState((s) => ({ ...s, data: { ...s.data, [path]: env }, done: s.done + 1 }));
        } catch {
          if (live) setState((s) => ({ ...s, done: s.done + 1, failed: s.failed + 1 }));
        }
      }
    };
    for (let i = 0; i < Math.min(concurrency, paths.length); i++) void worker();
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, concurrency]);
  return state;
}

export function useWatchlist(): [string[], (t: string) => void] {
  const read = (): string[] => {
    try {
      return JSON.parse(localStorage.getItem("ve.watch") ?? "[]");
    } catch {
      return [];
    }
  };
  const [list, setList] = useState<string[]>(read);
  const toggle = (t: string) => {
    const next = list.includes(t) ? list.filter((x) => x !== t) : [...list, t];
    localStorage.setItem("ve.watch", JSON.stringify(next));
    setList(next);
  };
  return [list, toggle];
}
