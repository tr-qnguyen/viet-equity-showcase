# Viet Equity frontend

Vite + React + TypeScript. Reads only from the read-only FastAPI (`/api/v1`); it never touches SQLite and does no financial arithmetic.

Run (two terminals, from the repository root):

```
.venv\Scripts\python.exe -m uvicorn --app-dir src viet_api:app --host 127.0.0.1 --port 8000
cd frontend
npm install        # first time only
npm run dev        # http://127.0.0.1:5173  (Vite proxies /api to port 8000)
```

Check: `npm run build` (type-check + production bundle).

Layout: `src/styles.css` (tokens, FireAnt-scale typography, motion), `src/format.ts` (display units, status chips), `src/api.ts` (fetch + hooks), `src/pages/*` (one file per screen, company tabs in `pages/company/`).

## Visual verification
Screenshots are taken with the installed Edge in headless mode, for example
`msedge --headless=new --window-size=1440,900 --virtual-time-budget=25000 --screenshot=out.png http://127.0.0.1:5173/`.
Useful URL parameters: `?theme=light|dark`, company `?tab=ratios|ai-analyst|...`, map `?unit=<province code>`. Headless Edge cannot go below ~500 px wide: for phone widths wrap the URL in an `<iframe width="390">` page.

## Map data
See `geo/README.md` (source, licence caveat, processing). `public/data/vn-provinces.json` holds 34 province-level units plus the Hoàng Sa and Trường Sa archipelagos.
