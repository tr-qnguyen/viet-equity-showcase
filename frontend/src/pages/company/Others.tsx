import { useState } from "react";
import { Link } from "react-router-dom";
import { useApi, type Company } from "../../api";
import { frameworkLabel } from "../../format";
import { Async, Notes, StatusChip } from "../../ui";

/* ---------------- Description (Overview tab, lower section) ---------------- */
export function Description({ ticker, company }: { ticker: string; company: Company }) {
  const profile = useApi<any>(`/companies/${ticker}/profile`);
  const industry = useApi<any>(`/companies/${ticker}/industry`);
  return (
    <div className="grid g2">
      <div className="card">
        <div className="cardhead"><h3>Business description</h3><span className="chip c-off">source VCI</span></div>
        <Async state={profile} rows={5}>
          {(d, env) => {
            const p = d?.profile ?? {};
            const desc = p.company_description?.value?.en || p.company_description?.value?.vi;
            const listing = p.listing?.value;
            const own = p.ownership_snapshot?.value;
            return (
              <>
                <p style={{ lineHeight: 1.7 }}>{desc ?? "No description stored."}</p>
                <div className="grid g3" style={{ marginTop: 18 }}>
                  <Fact label="Listing date" value={listing?.listing_date} />
                  <Fact label="Exchange" value={p.exchange?.value ?? company.exchange} />
                  <Fact label="Listed shares" value={own?.listed_shares ? new Intl.NumberFormat("en-US").format(own.listed_shares) : undefined} />
                </div>
                <div className="row" style={{ marginTop: 14 }}><StatusChip value={d?.profile_meta?.status ?? env.status} /><span className="small faint">retrieved {d?.profile_meta?.retrieved_at?.slice(0, 10) ?? "n/a"} from {d?.profile_meta?.provider ?? "n/a"}</span></div>
                <Notes notes={env.notes} />
              </>
            );
          }}
        </Async>
      </div>

      <div className="card">
        <div className="cardhead"><h3>Classification and business model</h3></div>
        <Async state={industry} rows={5}>
          {(d, env) => {
            const icb = d?.icb ?? {};
            const cp = d?.curated_profile ?? {};
            const en = d?.curated_profile_en ?? {};
            return (
              <>
                <div className="grid g3">
                  <Fact label="Framework" value={frameworkLabel(d?.framework ?? company.framework)} />
                  <Fact label="Structure" value={d?.structure?.replace?.(/_/g, " ")} />
                  <Fact label="ICB level 4" value={icb.icb_name_lv4_en ?? icb.icb_name_lv4_vi} />
                  <Fact label="ICB level 3" value={icb.icb_name_lv3_en ?? icb.icb_name_lv3_vi} />
                  <Fact label="ICB level 2" value={icb.icb_name_lv2_en ?? icb.icb_name_lv2_vi} />
                  <Fact label="ICB level 1" value={icb.icb_name_lv1_en ?? icb.icb_name_lv1_vi} />
                </div>
                {cp.business_model && <p style={{ marginTop: 18, lineHeight: 1.7 }}>{en.business_model ?? cp.business_model}</p>}
                <Claims title="Main products and services" items={cp.main_products_services} en={en.main_products_services} />
                <Claims title="Revenue drivers" items={cp.revenue_drivers} en={en.revenue_drivers} />
                <Claims title="Cost drivers" items={cp.main_cost_drivers ?? cp.cost_drivers} en={en.main_cost_drivers} />
                {!cp.business_model && <div className="callout" style={{ marginTop: 14 }}>No curated business-model text for this company yet.</div>}
                <Notes notes={env.notes} />
              </>
            );
          }}
        </Async>
      </div>
    </div>
  );
}

function Fact({ label, value }: { label: string; value?: string | null }) {
  return (
    <div>
      <div className="small faint">{label}</div>
      <div style={{ fontWeight: 600, marginTop: 2 }}>{value || "—"}</div>
    </div>
  );
}

function Claims({ title, items, en }: { title: string; items?: any[]; en?: string[] }) {
  if (!items || items.length === 0) return null;
  return (
    <div style={{ marginTop: 18 }}>
      <h4 style={{ marginBottom: 8 }}>{title}</h4>
      <div className="stack" style={{ gap: 8 }}>
        {items.map((it, i) => (
          <div key={i} style={{ borderLeft: "3px solid var(--bd)", paddingLeft: 12 }}>
            <div><StatusChip value={it.verification} /> {en?.[i] ?? it.text}{it.page ? <span className="micro faint"> · page {it.page}</span> : null}</div>
            {it.quote && <div className="small faint" style={{ marginTop: 4, fontStyle: "italic" }}>“{it.quote}” <span style={{ fontStyle: "normal" }}>(verbatim source quote)</span></div>}
          </div>
        ))}
      </div>
    </div>
  );
}

/* ---------------- Peers ---------------- */
export function Peers({ ticker }: { ticker: string }) {
  const state = useApi<any>(`/companies/${ticker}/peers`);
  return (
    <Async state={state} rows={5}>
      {(d, env) => {
        const cg = d?.comparable_group;
        return (
          <div className="grid g2">
            <div className="card">
              <div className="cardhead"><h3>Closest comparable group</h3>{cg && <span className="row"><span className="small faint">confidence</span><StatusChip value={cg.confidence} /></span>}</div>
              {cg && cg.members?.length ? (
                <>
                  <div className="row">{cg.members.map((m: string) => <Link key={m} className={`btn ${m === ticker ? "on" : ""}`} to={`/company/${m}`}>{m}</Link>)}</div>
                  <p className="muted" style={{ marginTop: 14, lineHeight: 1.6 }}>{cg.reason}</p>
                  <div className="row" style={{ marginTop: 10 }}>{(cg.criteria ?? []).map((c: string) => <span key={c} className="chip c-off">{c.replace(/_/g, " ")}</span>)}</div>
                  <div style={{ marginTop: 18 }}><Link className="btn primary" to={`/compare?t=${[ticker, ...cg.members.filter((m: string) => m !== ticker)].slice(0, 4).join(",")}`}>Compare these</Link></div>
                </>
              ) : (
                <div className="empty"><StatusChip value={cg?.status ?? "MISSING"} /><div style={{ marginTop: 8 }}>{cg?.reason ?? "No comparable peer in the tracked universe."}</div></div>
              )}
            </div>
            <div className="card">
              <div className="cardhead"><h3>Framework groups</h3></div>
              {(d?.framework_groups ?? []).map((g: any) => (
                <div key={g.group_id} style={{ marginBottom: 16 }}>
                  <div className="small faint" style={{ marginBottom: 6 }}>{g.group_id.replace("framework:", "")}</div>
                  <div className="row" style={{ gap: 6 }}>{g.members.map((m: string) => <Link key={m} className="chip c-info" to={`/company/${m}`}>{m}</Link>)}</div>
                </div>
              ))}
              <Notes notes={env.notes} />
            </div>
          </div>
        );
      }}
    </Async>
  );
}

/* ---------------- Developments ---------------- */
export function Developments({ ticker }: { ticker: string }) {
  const state = useApi<any[]>(`/companies/${ticker}/developments`);
  return (
    <Async state={state} rows={6}>
      {(list, env) =>
        !list || list.length === 0 ? (
          <div className="callout"><StatusChip value={env.status} /> No qualifying development recorded. {env.notes.join(" ")}</div>
        ) : (
          <div className="stack stagger">
            {list.map((d, i) => <DevCard key={d.development_id} d={d} i={i} />)}
            <Notes notes={env.notes} />
          </div>
        )
      }
    </Async>
  );
}

function DevCard({ d, i }: { d: any; i: number }) {
  const [open, setOpen] = useState(false);
  const st = d.current_status ?? {};
  const en = d.en ?? {};                       // curated English translation; the Vietnamese record is the source
  return (
    <div className="card hover" style={{ ["--i" as string]: i }}>
      <div className="cardhead">
        <h4>{en.name ?? d.name}</h4>
        <div className="row">
          <StatusChip value={st.status} label={st.status?.replace(/_/g, " ")} />
          {d.priority && <span className="chip c-off">{d.priority}</span>}
          <StatusChip value={d.confirmation_level} />
        </div>
      </div>
      <div className="row small muted" style={{ gap: "4px 18px" }}>
        {d.kind && <span>{String(d.kind).replace(/_/g, " ")}</span>}
        {d.location && <span>📍 {en.location ?? d.location}</span>}
        {st.effective_date && <span>as of {st.effective_date}</span>}
        {d.investment?.value_text && <span>{d.investment.value_text}</span>}
      </div>
      {(en.description ?? d.description_vi) && <p style={{ marginTop: 12, lineHeight: 1.7 }}>{en.description ?? d.description_vi}</p>}
      <button className="btn" style={{ marginTop: 12 }} onClick={() => setOpen(!open)} aria-expanded={open}>{open ? "Hide" : "Show"} detail and sources</button>
      {open && (
        <div className="tabpane" style={{ marginTop: 14 }}>
          {(en.why_it_matters ?? d.why_it_matters_vi) && <p className="muted" style={{ lineHeight: 1.7 }}><b>Why it matters: </b>{en.why_it_matters ?? d.why_it_matters_vi}</p>}
          {en.effect && <p className="muted" style={{ lineHeight: 1.7, marginTop: 8 }}><b>Possible effect: </b>{en.effect}</p>}
          {((en.risks ?? d.risks_vi)?.length ?? 0) > 0 && <p className="muted" style={{ lineHeight: 1.7, marginTop: 8 }}><b>Risks: </b>{[].concat(en.risks ?? d.risks_vi).join(" · ")}</p>}
          {(d.status_history?.length ?? 0) > 0 && (
            <div style={{ marginTop: 12 }}>
              <div className="eyebrow">Status history</div>
              {d.status_history.map((h: any, k: number) => <div key={k} className="small" style={{ marginTop: 4 }}>{h.effective_date} · {h.status?.replace(/_/g, " ")} — {h.note}</div>)}
            </div>
          )}
          <div style={{ marginTop: 12 }}>
            <div className="eyebrow">Sources (quotes verified on the cited page)</div>
            {(d.sources ?? []).map((s: any) => (
              <div key={s.source_ref} className="small" style={{ marginTop: 8 }}>
                <a href={s.url} target="_blank" rel="noreferrer noopener">{s.title ?? s.url}</a>
                <span className="faint"> · page {s.page ?? "n/a"} · published {s.published_at ?? "date not stored"}</span>
                {s.quote && <div className="faint" style={{ fontStyle: "italic" }}>“{s.quote}”</div>}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
