# Closed beta (5-8 people), 2026-11-25

## Run it
1. `powershell -ExecutionPolicy Bypass -File scripts\start_beta.ps1` (first run builds the frontend; `-NoBuild` skips it). It starts the read-only API (127.0.0.1:8000, AI drafts = `draft_v10`), the built app (127.0.0.1:5173) and the password gateway (127.0.0.1:5174).
2. Password: `logs\beta_password.txt` (git-ignored, 16 random characters, created on first start; any user name works).
3. Tunnel (NOT installed by the assistant: installing a program that exposes the machine to the internet was blocked, the owner must do it): `winget install Cloudflare.cloudflared`, then `cloudflared tunnel --url http://127.0.0.1:5174`. It prints a `https://....trycloudflare.com` address (no account; the address changes each start; send it to the testers together with the password). Point the tunnel ONLY at 5174.
4. Stop: `powershell -ExecutionPolicy Bypass -File scripts\start_beta.ps1 -Stop`. The PC must stay on while people use it.
- Verified locally: no password 401, wrong password 401, right password 200, POST 405 even with the password, 8 wrong tries lock a client out (429, `tests/test_beta_gateway.py`).
- Not verified: the tunnel itself, any access from outside the machine.

## News: what may be shown (research result, not legal advice)
- The project decision of 2026-11-24 stays: a public URL is not a display licence; `data_sources/news_sources.json` is unchanged (no `public_display: YES`).
- Legal lead: Vietnamese IP law (Art. 15(1)) excludes "pure news reporting" from copyright protection; facts / headlines are not the same as an article's analysis, and a site's own terms still apply. Source: thuvienphapluat.vn / luatvietnam.vn summaries; the statute text itself was not read.
- Only registered source with explicit terms: VnExpress RSS "free for individuals and non-profit organisations", attribution requested, public display requires written confirmation (already recorded). A free closed beta is plausibly "non-profit", but this is the owner's call.
- No HOSE / HNX / UBCKNN reuse terms were found.
- What already works without a licence question: the 158 `developments` (48 of 50 tickers), each tied to an official-document quote verified on the page.
- Suggested next step for a real licence: send a short written request (purpose: closed non-commercial research beta, 5-8 named users, headline + link + attribution only) to VnExpress, Vietstock and CafeF, and keep the reply under `evidence/`.

## Industry map
- Relations exist only where an official document states them (6 verified supply-chain edges). The two new candidates (VHM-VIC related-party payable, SSB-PLX bank client) are not supply-chain edges and were not added.
- Legitimate ways to grow it: (a) annual-report sections on customers / suppliers / input materials for the 50 tickers (needs reading, pages must be quoted), (b) the owner's own written list, verified against a quote. Nothing is added without a quote.
