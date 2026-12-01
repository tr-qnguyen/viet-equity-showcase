import { useEffect, useState, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";

export interface NewsEvent {
  event_id: string;
  title: string;
  date: string;
  category_vi: string;
  materiality: string;
  confirmation: string;
  confirmation_level: string;
  horizon: string;
  explanation?: Record<string, string>;
  tickers: { ticker: string; link_scope: string; channel: string; rationale: string; basis: string }[];
  display_permitted: boolean;
  sources: { url: string; publisher: string; source_type: string; published_at: string }[];
  scope: string;
}


const SCOPE_LABEL: Record<string, string> = { company: "Company", industry: "Industry", macro: "Macro", long_term: "Long term" };
const scopeLabel = (s: string) => SCOPE_LABEL[s] ?? s;

/** Impact scale, assessed when the event was reviewed. Only strong (or likely strong) impact is shown: owner decision 2026-11-27. */
const IMPACT: Record<string, { label: string; color: string; bars: number }> = {
  CRITICAL: { label: "Critical", color: "#e5484d", bars: 3 },
  HIGH: { label: "High", color: "#fb923c", bars: 2 },
};

const uniqueTickers = (e: NewsEvent) => [...new Set(e.tickers.map((t) => t.ticker))];
const timeOf = (iso?: string) => (iso ? new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "—");
const localDay = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const dayLabel = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

export function ImpactIcon({ level }: { level: string }) {
  const m = IMPACT[level] ?? { label: level, color: "#8294ab", bars: 1 };
  return (
    <span className="imp" title={`${m.label} impact`} role="img" aria-label={`${m.label} impact`} style={{ ["--ic" as string]: m.color }}>
      {[0, 1, 2].map((i) => <i key={i} className={i < m.bars ? "on" : ""} />)}
    </span>
  );
}

function Detail({ e, notes }: { e: NewsEvent; notes: boolean }) {
  const s = e.sources[0];
  const x = e.explanation ?? {};
  const rows = e.tickers.filter((t) => t.basis === "RULE");
  return (
    <div className="ffdetail">
      <div className="ffgrid">
        <div><span>Source</span><b>{s ? `${s.publisher} · ${s.source_type.toLowerCase()}` : "—"}</b></div>
        <div><span>Published</span><b>{s?.published_at ? new Date(s.published_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "—"}</b></div>
        <div><span>Type</span><b>{e.category_vi}</b></div>
        <div><span>Horizon</span><b>{e.horizon.replace(/_/g, " ").toLowerCase()}</b></div>
        <div><span>Confirmation</span><b>{e.confirmation.replace(/_/g, " ").toLowerCase()} ({e.confirmation_level.toLowerCase()})</b></div>
        <div><span>Impact</span><b>{(IMPACT[e.materiality]?.label ?? e.materiality)}</b></div>
      </div>
      {rows.length > 0 && (
        <div className="small" style={{ marginTop: 12 }}>
          <div className="faint" style={{ marginBottom: 6 }}>Why these companies (rule-based link)</div>
          {rows.map((t, i) => <div key={i} className="ffwhy"><Link to={`/company/${t.ticker}`} className="chip c-info">{t.ticker}</Link><span className="muted">{t.channel.replace(/_/g, " ")} · {t.link_scope.toLowerCase()}</span></div>)}
        </div>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        {s && <a className="btn sm" href={s.url} target="_blank" rel="noreferrer noopener">Open original article ↗</a>}
        <span className="small faint">{e.display_permitted ? "" : "Research use only: the source has not granted a display licence."}</span>
      </div>
      {notes && (
        <div className="evidence" style={{ marginTop: 12 }}>
          <div className="small faint" style={{ marginBottom: 6 }}>Our notes: written by rules / AI from the article, not reviewed by a person.</div>
          {x.what_happened && <p><b>What happened: </b>{x.what_happened}</p>}
          {x.why_it_matters && <p><b>Why it matters: </b>{x.why_it_matters}</p>}
          {x.risks && <p><b>Risks: </b>{x.risks}</p>}
          {x.uncertain && <p><b>Not known: </b>{x.uncertain}</p>}
        </div>
      )}
    </div>
  );
}

/** Calendar-style table: grouped by day, one dense row per event, click a row to open its detail. */
export function NewsTable({ events, notes, empty, openFirst = false }: { events: NewsEvent[]; notes: boolean; empty: string; openFirst?: boolean }) {
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    if (openFirst && events.length && open === null) setOpen(events[0].event_id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openFirst, events.length]);
  if (events.length === 0) return <div className="empty">{empty}</div>;
  const today = localDay();
  const days = [...new Set(events.map((e) => e.date))];
  const toggle = (id: string) => setOpen(open === id ? null : id);
  const key = (id: string) => (ev: KeyboardEvent) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      toggle(id);
    }
  };
  return (
    <div className="fft" role="table" aria-label="News events">
      <div className="ffhead" role="row">
        <span>Time</span><span>Impact</span><span>Companies</span><span>Event</span><span>Type</span><span>Source</span><span />
      </div>
      {days.map((d) => (
        <div key={d} role="rowgroup">
          <div className={`ffday${d === today ? " today" : ""}`}>{dayLabel(d)}{d === today && <b>Today</b>}</div>
          {events.filter((e) => e.date === d).map((e) => {
            const s = e.sources[0];
            const isOpen = open === e.event_id;
            return (
              <div key={e.event_id} className={`ffrow${isOpen ? " open" : ""}`} role="row">
                <div className="ffline" role="button" tabIndex={0} aria-expanded={isOpen} onClick={() => toggle(e.event_id)} onKeyDown={key(e.event_id)}>
                  <span className="fftime">{timeOf(s?.published_at)}</span>
                  <span><ImpactIcon level={e.materiality} /></span>
                  <span className="fftk">{uniqueTickers(e).slice(0, 4).map((t) => <b key={t}>{t}</b>)}{uniqueTickers(e).length > 4 && <em>+{uniqueTickers(e).length - 4}</em>}</span>
                  <span className="fftitle">{e.title}</span>
                  <span className="ffcat">{scopeLabel(e.scope)}</span>
                  <span className="ffsrc">{s?.publisher ?? "—"}</span>
                  <span className="ffcaret" aria-hidden="true">{isOpen ? "▴" : "▾"}</span>
                </div>
                {isOpen && <Detail e={e} notes={notes} />}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}
