import { Link } from "react-router-dom";
import { useApi, useWatchlist } from "../api";
import { useMotion, useTheme } from "../Layout";
import { StatusChip } from "../ui";

export function Settings() {
  const [theme, toggle] = useTheme();
  const [motion, setMotion] = useMotion();
  const [watch, toggleWatch] = useWatchlist();
  const health = useApi<unknown>("/health");
  return (
    <>
      <div className="pagehead"><div><h1>Settings</h1></div></div>
      <div className="grid g2">
        <div className="card">
          <h3>Appearance</h3>
          <div className="seg" role="group" aria-label="Theme">
            <button className={theme === "dark" ? "active" : ""} onClick={() => theme !== "dark" && toggle()}>Dark</button>
            <button className={theme === "light" ? "active" : ""} onClick={() => theme !== "light" && toggle()}>Light</button>
          </div>
          <p className="small faint" style={{ marginTop: 12 }}>Saved in this browser.</p>
          <h3 style={{ marginTop: 24 }}>Motion and effects</h3>
          <div className="seg" role="group" aria-label="Motion">
            <button className={motion === "full" ? "active" : ""} onClick={() => setMotion("full")}>Full</button>
            <button className={motion === "system" ? "active" : ""} onClick={() => setMotion("system")}>Follow system</button>
            <button className={motion === "reduced" ? "active" : ""} onClick={() => setMotion("reduced")}>Reduced</button>
          </div>
          <p className="small faint" style={{ marginTop: 12, lineHeight: 1.7 }}>Full keeps page transitions, glow on hover, the moving ticker and chart drawing. If Windows has “Show animations” turned off, choose Full here to keep them anyway, or Follow system to respect that setting.</p>
          <h3 style={{ marginTop: 24 }}>Language</h3>
          <div className="seg"><button className="active">English</button><button disabled title="Not translated yet" style={{ opacity: 0.5 }}>Tiếng Việt (soon)</button></div>
        </div>
        <div className="card">
          <h3>Data and storage</h3>
          <div className="row"><span>API connection</span>{health.loading ? <span className="muted">checking…</span> : health.error ? <StatusChip value="BLOCKED" label="not reachable" /> : <StatusChip value="OK" label="connected" />}</div>
          <p className="small faint" style={{ marginTop: 12, lineHeight: 1.7 }}>The app only reads from the read-only Viet Equity API (/api/v1). It never writes to the databases.</p>
          <div className="row" style={{ marginTop: 18 }}>
            <span>Watchlist: {watch.length} companies</span>
            <button className="btn" disabled={watch.length === 0} onClick={() => watch.forEach((t) => toggleWatch(t))}>Clear</button>
          </div>
        </div>
      </div>
    </>
  );
}

const GLOSSARY: [string, string][] = [
  ["OK", "Stored and checked by the backend."],
  ["PARTIAL", "Stored with known gaps, or an unreviewed draft."],
  ["MISSING", "Nothing stored yet."],
  ["NOT_AVAILABLE", "No source that may legally or contractually be used (for example prices)."],
  ["BLOCKED", "A source exists but cannot be read."],
  ["UNVERIFIED", "Value stored from the data provider but not yet matched to an audited statement."],
  ["NOT_EVALUABLE", "A needed input is missing; the reason is shown."],
  ["RULE-BASED", "Written by fixed rules straight from stored figures; each sentence names the numbers it uses."],
  ["AI DRAFT", "Commentary written by an AI model. Not reviewed, so it is kept out of the app until a person checks it."],
];

export function Help() {
  return (
    <>
      <div className="pagehead"><div><h1>Help</h1></div></div>
      <div className="grid g2">
        <div className="card">
          <h3>Status labels</h3>
          <div className="stack" style={{ gap: 12 }}>
            {GLOSSARY.map(([k, v]) => (
              <div key={k} className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
                <div style={{ width: 140, flex: "none" }}><StatusChip value={k} label={k.replace("_", " ")} /></div>
                <span className="muted" style={{ lineHeight: 1.6 }}>{v}</span>
              </div>
            ))}
          </div>
        </div>
        <div className="stack">
          <div className="card">
            <h3>Shortcuts</h3>
            <div className="row"><span className="kbd" style={{ marginLeft: 0 }}>Ctrl K</span><span>Search any ticker or page</span></div>
            <div className="row" style={{ marginTop: 10 }}><span className="kbd" style={{ marginLeft: 0 }}>Esc</span><span>Close search or a side panel</span></div>
          </div>
          <div className="card">
            <h3>How to read the numbers</h3>
            <ul className="muted" style={{ lineHeight: 1.8, paddingLeft: 18, margin: 0 }}>
              <li>Amounts are shown in VND billions (the stored value divided by 10⁹).</li>
              <li>Ratios are shown as percentages or multiples; the backend calculates them.</li>
              <li>“Parent” figures belong to the parent company's shareholders; “total” includes minority interests.</li>
              <li>Annual values are never compared with interim ones.</li>
              <li>Open a metric card to see its definition and inputs.</li>
            </ul>
            <p className="small faint" style={{ marginTop: 12 }}>This is a research tool, not investment advice.</p>
          </div>
        </div>
      </div>
    </>
  );
}

export function Account() {
  return (
    <>
      <div className="pagehead"><div><h1>Account</h1></div></div>
      <div className="card" style={{ maxWidth: 640 }}>
        <h3>No account</h3>
        <p className="muted" style={{ lineHeight: 1.7 }}>There is no personal account. The closed beta is protected by one shared password; the app keeps no profile about you. Your watchlist and theme are stored in this browser only, so they do not follow you to another device.</p>
        <p className="small faint" style={{ marginTop: 12 }}>Accounts, sync and sharing would need a backend change and are not part of this version.</p>
      </div>
    </>
  );
}

export function NotFound() {
  return (
    <div className="empty" style={{ padding: 80 }}>
      <h2>Page not found</h2>
      <p className="muted" style={{ margin: "12px 0 20px" }}>That address does not exist.</p>
      <Link className="btn primary" to="/">Back to dashboard</Link>
    </div>
  );
}
