"""Builds the online demo (GitHub Pages): records the API answers the web app asks for, from the DEMO database only.

1. Run the API on the demo data (a clone after scripts/setup_demo.py), e.g. on port 8001:
       python -m uvicorn --app-dir src viet_api:app --port 8001
2. Run this recorder on port 8000 (the port the Vite dev server forwards /api to) and start `npm run dev`:
       python scripts/record_static_demo.py --upstream http://127.0.0.1:8001 --out frontend/dist-demo-api --visit
   With --visit it opens every page in headless Edge (pages x tabs below) so the app itself requests what it needs.
3. `npx vite build --mode demo`, then copy the recorded files to dist/api/ and publish dist/ (gh-pages branch).

Only GET answers with status 200 are kept; the file name rule matches frontend/src/staticDemo.ts.
"""
import argparse
import json
import shutil
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TICKERS = ["VNM", "FPT", "MSN", "VIC", "POW"]
TABS = ["overview", "financials", "ratios", "valuation", "peers", "developments", "analysis"]
PAGES = ["/", "/companies", "/screener", "/compare", "/map", "/help", "/settings"]
PAGES += [f"/company/{t}?tab={tab}" for t in TICKERS for tab in TABS]
PAGES += ["/compare?t=" + ",".join(TICKERS[:4])]


def key(raw_path: str) -> str:
    """Same rule as staticKey(): the request target as sent, minus /api/v1/, other characters as _<hex>."""
    rest = raw_path[len("/api/v1/"):]
    return "".join(c if c.isascii() and (c.isalnum() or c in "._-") else f"_{ord(c):x}" for c in rest)


def only_demo_companies(body: bytes) -> bytes:
    """A list of per-company rows (companies, coverage, readiness) keeps the demo companies only: the other 45 have no data
    in the demo database and would show as empty rows everywhere."""
    try:
        envelope = json.loads(body)
    except ValueError:
        return body
    data = envelope.get("data") if isinstance(envelope, dict) else None
    if not (isinstance(data, list) and data and all(isinstance(r, dict) and "ticker" in r for r in data)):
        return body
    envelope["data"] = [r for r in data if r["ticker"] in TICKERS]
    if isinstance(envelope.get("meta"), dict) and "total" in envelope["meta"]:
        envelope["meta"]["total"] = len(envelope["data"])
    return json.dumps(envelope, ensure_ascii=False).encode("utf-8")


def make_handler(upstream: str, out: Path, seen: set):
    class Recorder(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                with urllib.request.urlopen(upstream + self.path, timeout=120) as r:
                    status, body, ctype = r.status, r.read(), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                status, body, ctype = e.code, e.read(), e.headers.get("Content-Type", "application/json")
            if status == 200 and self.path.startswith("/api/v1/"):
                body = only_demo_companies(body)
                (out / f"{key(self.path)}.json").write_bytes(body)
                seen.add(self.path)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    return Recorder


def visit(app: str, edge: str, budget_ms: int):
    for page in PAGES:
        subprocess.run([edge, "--headless=new", "--disable-gpu", f"--virtual-time-budget={budget_ms}", "--window-size=1440,3000",
                        "--dump-dom", app + page], capture_output=True, timeout=180)
        print("visited", page, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upstream", default="http://127.0.0.1:8001", help="API running on the DEMO database")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--out", default="frontend/dist-demo-api")
    ap.add_argument("--visit", action="store_true", help="open every page in headless Edge, then stop")
    ap.add_argument("--app", default="http://127.0.0.1:5173")
    ap.add_argument("--edge", default=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    ap.add_argument("--budget-ms", type=int, default=20000)
    args = ap.parse_args(argv)
    with urllib.request.urlopen(args.upstream + "/api/v1/companies?limit=100", timeout=60) as r:
        total = r.read().count(b'"ticker"')
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    seen: set = set()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.upstream, out, seen))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"recording {args.upstream} on port {args.port} ({total} companies listed) -> {out}", flush=True)
    if not args.visit:
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    else:
        visit(args.app, args.edge, args.budget_ms)
    server.shutdown()
    print(f"recorded {len(seen)} answers")


if __name__ == "__main__":
    sys.exit(main())
