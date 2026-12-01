import { useEffect, useMemo, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useApi, type Company } from "./api";
import TickerTape from "./TickerTape";
import { Icons } from "./ui";
import { STATIC } from "./staticDemo";

const NAV: { to: string; label: string; soon?: boolean }[] = [
  { to: "/", label: "Dashboard" },
  { to: "/companies", label: "Companies" },
  { to: "/screener", label: "Screener" },
  { to: "/compare", label: "Compare" },
  { to: "/map", label: "Industry map" },
];

/** Ends the beta session at the gateway (POST, same origin), then shows the welcome page. Outside the beta gateway
 *  (local development) the request simply fails and the welcome page is opened anyway. */
function signOut() {
  fetch("/auth/logout", { method: "POST", credentials: "same-origin" }).finally(() => location.assign("/welcome"));
}

export function useTheme(): [string, () => void] {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme ?? "dark");
  const toggle = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("ve.theme", next);
    setTheme(next);
  };
  return [theme, toggle];
}

export type MotionMode = "full" | "system" | "reduced";
export function useMotion(): [MotionMode, (m: MotionMode) => void] {
  const [mode, setMode] = useState<MotionMode>(() => (localStorage.getItem("ve.motion") as MotionMode) || "full");
  const set = (m: MotionMode) => {
    localStorage.setItem("ve.motion", m);
    const reduced = m === "reduced" || (m === "system" && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    document.documentElement.dataset.motion = reduced ? "reduced" : "full";
    setMode(m);
  };
  return [mode, set];
}

function CommandBar({ onClose }: { onClose: () => void }) {
  const nav = useNavigate();
  const companies = useApi<Company[]>("/companies?limit=100");
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);

  const items = useMemo(() => {
    const pages = NAV.map((n) => ({ key: n.to, title: n.label, hint: "Page", to: n.to }));
    const cs = (companies.env?.data ?? []).map((c) => ({ key: c.ticker, title: c.ticker, hint: c.name, to: `/company/${c.ticker}` }));
    const needle = q.trim().toLowerCase();
    const all = [...cs, ...pages];
    return (needle ? all.filter((i) => i.title.toLowerCase().includes(needle) || i.hint.toLowerCase().includes(needle)) : all).slice(0, 12);
  }, [companies.env, q]);

  const go = (to: string) => {
    nav(to);
    onClose();
  };
  return (
    <div className="overlay" onMouseDown={onClose} role="dialog" aria-modal="true" aria-label="Command bar">
      <div className="cmd" onMouseDown={(e) => e.stopPropagation()}>
        <input
          ref={ref}
          value={q}
          placeholder="Search a ticker, company or page"
          onChange={(e) => {
            setQ(e.target.value);
            setSel(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") onClose();
            else if (e.key === "ArrowDown") (e.preventDefault(), setSel((s) => Math.min(s + 1, items.length - 1)));
            else if (e.key === "ArrowUp") (e.preventDefault(), setSel((s) => Math.max(s - 1, 0)));
            else if (e.key === "Enter" && items[sel]) go(items[sel].to);
          }}
        />
        <ul>
          {items.map((i, k) => (
            <li key={i.key + i.to} className={k === sel ? "sel" : ""} onMouseEnter={() => setSel(k)} onClick={() => go(i.to)}>
              <b className="tk">{i.title}</b>
              <span className="muted small">{i.hint}</span>
            </li>
          ))}
          {items.length === 0 && <li className="muted">No match</li>}
        </ul>
      </div>
    </div>
  );
}

export default function Layout() {
  const [theme, toggleTheme] = useTheme();
  const [cmd, setCmd] = useState(false);
  const loc = useLocation();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmd((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="shell">
      <aside className="rail" aria-label="Account and settings">
        <div className="logo" aria-hidden="true">V</div>
        <NavLink to="/settings" data-tip="Settings" aria-label="Settings">{Icons.settings}</NavLink>
        <NavLink to="/help" data-tip="Help" aria-label="Help">{Icons.help}</NavLink>
        <div className="spacer" />
        <button className="railbtn" data-tip={theme === "dark" ? "Light theme" : "Dark theme"} onClick={toggleTheme} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}>
          {theme === "dark" ? Icons.sun : Icons.moon}
        </button>
        <NavLink to="/account" data-tip="Account" aria-label="Account">{Icons.user}</NavLink>
        {!STATIC && <button className="railbtn" data-tip="Sign out" aria-label="Sign out" onClick={signOut}>{Icons.logout}</button>}
      </aside>

      <div className="main">
        <header className="topbar">
          <NavLink to="/" className="brand" style={{ textDecoration: "none" }}>
            <span className="viet">Viet</span><b>Equity</b>
          </NavLink>
          <nav className="nav" aria-label="Main">
            {NAV.map((n) => (
              <NavLink key={n.to} to={n.to} end={n.to === "/"} className={n.soon ? "soon" : undefined}>
                {n.label}
              </NavLink>
            ))}
          </nav>
          <button className="searchbtn" onClick={() => setCmd(true)} aria-label="Open search (Ctrl+K)">
            {Icons.search}
            <span className="t">Search</span>
            <span className="kbd">Ctrl K</span>
          </button>
        </header>
        {STATIC && (
          <div className="demobar" role="note">
            Online demo: a read-only snapshot. Full data for <b>VNM, FPT, MSN, VIC, POW</b> (2022-2025, every year checked against the audited report); other companies show what the demo data lacks. The valuation calculator needs the local Python API.{" "}
            <a href="https://github.com/tr-qnguyen/viet-equity-showcase">Source code</a>
          </div>
        )}
        <TickerTape />
        <div key={loc.pathname} className="page">
          <Outlet />
          <footer className="footer">
            <span>Read-only research tool · data from the Viet Equity API</span>
            <span>Stock analysis is rule-based from stored figures · AI commentary is held back until reviewed · not investment advice</span>
            <span>No market price feed: the Valuation tab uses the price you enter</span>
          </footer>
        </div>
      </div>
      {cmd && <CommandBar onClose={() => setCmd(false)} />}
    </div>
  );
}
