import { Link } from "react-router-dom";
import { useApi } from "./api";
import { Async, StatusChip } from "./ui";

// Corporate calendar (market_events.db, curated from company / exchange announcements). Read-only.
interface CalEvent {
  event_id: string; ticker: string; event_type: string; event_date: string; date_status: string; title: string;
  details: { amount_per_share_vnd?: number; ratio?: string; record_date?: string; ex_date?: string; payment_date?: string };
  source_type: string; source_url: string; published_at: string | null; verification_status: string;
}

const TYPE: Record<string, string> = { agm: "AGM", egm: "EGM", cash_dividend: "Cash dividend", stock_dividend: "Stock dividend",
  rights_issue: "Rights issue", share_issuance: "Share issuance", other_corporate: "Corporate event" };

export default function CalendarCard({ ticker }: { ticker?: string }) {
  const state = useApi<CalEvent[]>(ticker ? `/companies/${ticker}/calendar` : "/calendar");
  const today = new Date().toISOString().slice(0, 10);
  return (
    <section className="card">
      <div className="cardhead"><h3>Corporate calendar</h3><span className="small faint">last 60 days and next 12 months · from official announcements</span></div>
      <Async state={state} rows={2}>
        {(d, env) => !d || d.length === 0 ? <p className="para small faint">No dividend, meeting or issuance date recorded{ticker ? ` for ${ticker}` : ""}.</p> : (
          <>
            <div className="tablewrap"><table className="t">
              <thead><tr><th>Date</th>{!ticker && <th>Ticker</th>}<th>Event</th><th>Details</th><th>Source</th></tr></thead>
              <tbody>{d.map((e) => (
                <tr key={e.event_id} style={{ opacity: e.event_date < today ? 0.65 : 1 }}>
                  <td className="num">{e.event_date}{e.date_status === "expected" && <div className="micro faint">expected</div>}{e.event_date < today && <div className="micro faint">past</div>}</td>
                  {!ticker && <td><Link to={`/company/${e.ticker}?tab=news`}>{e.ticker}</Link></td>}
                  <td><b>{TYPE[e.event_type] ?? e.event_type}</b><div className="small">{e.title}</div></td>
                  <td className="small">
                    {e.details.amount_per_share_vnd !== undefined && <div>VND {e.details.amount_per_share_vnd.toLocaleString("en-US")} per share</div>}
                    {e.details.ratio && <div>ratio {e.details.ratio}</div>}
                    {e.details.ex_date && <div>ex-date {e.details.ex_date}</div>}
                    {e.details.record_date && <div>record {e.details.record_date}</div>}
                    {e.details.payment_date && <div>payment {e.details.payment_date}</div>}
                  </td>
                  <td className="small"><a href={e.source_url} target="_blank" rel="noreferrer noopener">{new URL(e.source_url).hostname}</a><div className="micro faint">{e.source_type}</div>
                    {e.verification_status !== "verified" && <div><StatusChip value="PARTIAL" label="unverified" /></div>}</td>
                </tr>))}</tbody>
            </table></div>
            <p className="micro faint" style={{ marginTop: 8 }}>{env.notes.join(" ")}</p>
          </>
        )}
      </Async>
    </section>
  );
}
