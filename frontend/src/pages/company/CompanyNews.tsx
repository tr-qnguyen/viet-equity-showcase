import { useApi } from "../../api";
import { NewsTable, type NewsEvent } from "../../news";
import { Async, Notes, StatusChip } from "../../ui";
import CalendarCard from "../../Calendar";

type Sections = Record<string, Omit<NewsEvent, "scope">[]>;
interface ThreadState { state: string; effective_date: string | null; effective_date_status: string; confirmation: string; source_ref: string;
  expected_next: string | null; next_check_date: string | null; note: string | null; recorded_at: string }
interface Thread { thread_id: string; title: string; thread_type: string; open: boolean; current: ThreadState; flags: string[]; history: ThreadState[] }

export default function CompanyNews({ ticker }: { ticker: string }) {
  const state = useApi<Sections>(`/companies/${ticker}/news?limit=100`);
  return (
    <div className="stack">
      <CalendarCard ticker={ticker} />
      <EventThreads ticker={ticker} />
      <Async state={state} rows={4}>
        {(d, env) => {
          const events: NewsEvent[] = Object.entries(d ?? {}).flatMap(([scope, list]) => (Array.isArray(list) ? list.map((e) => ({ ...e, scope })) : []));
          const seen = new Set<string>();
          const unique = events.filter((e) => !seen.has(e.event_id) && seen.add(e.event_id)).sort((a, b) => b.date.localeCompare(a.date));
          const collected = env.meta?.last_collected_at as string | undefined;
          return (
            <div className="panel" style={{ padding: 0, overflow: "hidden" }}>
              <div className="cardhead" style={{ padding: "16px 20px 0" }}><h3>News affecting {ticker}</h3><span className="small faint">{unique.length ? `${unique.length} reviewed · original-language headlines` : "none reviewed yet"}</span></div>
              <div className="small faint" style={{ padding: "0 20px 12px" }}>
                Research use only: titles and links to the original articles. News is collected daily and reviewed by a person once a week
                {collected ? ` (last collection ${collected.slice(0, 10)})` : ""}; days the collector did not run are not covered.
                {" "}Only news tied to {ticker} (laws, policies or projects that name its business) is shown; general political and macroeconomic news is not covered.
              </div>
              <NewsTable events={unique} notes={false} empty="No reviewed news event is linked to this company yet." />
              <Excluded ticker={ticker} />
              <div style={{ padding: "0 20px 14px" }}><Notes notes={env.notes} /></div>
            </div>
          );
        }}
      </Async>
    </div>
  );
}

interface ExcludedItem { id: string; title: string; date: string; stage: string; decided_by: string; reason: string; url: string | null }
const DECIDER: Record<string, string> = { rule: "filter rule", ai: "AI classifier", reviewer: "reviewer" };

/** News that named the company but is not shown, each with who excluded it and why. */
function Excluded({ ticker }: { ticker: string }) {
  const state = useApi<ExcludedItem[]>(`/companies/${ticker}/news/excluded`);
  const items = state.env?.data;
  if (!items?.length) return null;
  return (
    <details style={{ padding: "0 20px 12px" }}>
      <summary className="small faint" style={{ cursor: "pointer" }}>Not shown: {items.length} news item{items.length > 1 ? "s" : ""} named {ticker}, and why</summary>
      {items.map((i) => (
        <p key={i.id} className="para small">
          <span className="faint">{i.date} · excluded by {DECIDER[i.decided_by] ?? i.decided_by}</span>{" · "}
          {i.url ? <a href={i.url} target="_blank" rel="noreferrer noopener">{i.title}</a> : i.title}
          <br /><span className="muted">Reason: {i.reason}</span>
        </p>
      ))}
    </details>
  );
}

const FLAG_LABEL: Record<string, string> = { OVERDUE: "check overdue", SUGGEST_CLOSE: "no update for 180 days", UNCONFIRMED: "press report only" };

function EventThreads({ ticker }: { ticker: string }) {
  const state = useApi<Thread[]>(`/companies/${ticker}/event-threads`);
  return (
    <section className="card">
      <div className="cardhead"><h3>Events being followed</h3><span className="small faint">updated only by a reviewer · outcomes need an official document</span></div>
      <Async state={state} rows={2}>
        {(d) => !d || d.length === 0 ? <p className="para small faint">No corporate event is being followed for {ticker} yet.</p> : (
          <>{d.map((t) => (
            <div key={t.thread_id} className="prose-topic">
              <div className="head">
                <strong className="small">{t.title}</strong>
                <StatusChip value={t.open ? "PARTIAL" : "OK"} label={t.open ? t.current.state.toLowerCase().replace(/_/g, " ") : `closed: ${t.current.state.toLowerCase().replace(/_/g, " ")}`} />
                {t.flags.map((f) => <StatusChip key={f} value="WARNING" label={FLAG_LABEL[f] ?? f} />)}
              </div>
              <p className="para small">
                {t.thread_type.replace(/_/g, " ")} · {t.current.effective_date ? `${t.current.effective_date_status === "expected" ? "expected" : "on"} ${t.current.effective_date} · ` : ""}
                {t.current.confirmation.toLowerCase().replace(/_/g, " ")} ({t.current.source_ref})
                {t.open && t.current.expected_next ? ` · next step: ${t.current.expected_next}` : ""}{t.open && t.current.next_check_date ? `, check on ${t.current.next_check_date}` : ""}
              </p>
              {t.history.length > 1 && <p className="para micro faint">History: {t.history.map((h) => `${h.state.toLowerCase()} (${(h.effective_date ?? h.recorded_at).slice(0, 10)})`).join(" → ")}</p>}
            </div>))}</>
        )}
      </Async>
    </section>
  );
}
