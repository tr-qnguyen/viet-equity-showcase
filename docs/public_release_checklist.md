# Before making Viet Equity public (checked 2026-12-01)

**Why this matters.** Most numbers in this repository come from VCI through vnstock. The vnstock 4.0.5 licence is
personal / non-commercial, and VCI's terms for redistributing its data are not confirmed (`docs/archive/data_licensing_20261126.md`).
VnExpress headlines may be used for personal / non-profit work but not displayed publicly (`data_sources/news_sources.json`).

**Git history is public too.** Turning this repository public publishes every past commit, including files deleted
later. Removing files now does not help unless history is rewritten, which this project does not do. Safe route: keep
this repository private and publish a **separate public repository** made from one clean snapshot (one commit,
no history) that leaves out the files below.

## Tracked files that carry provider data or news headlines (leave out of a public copy)

| Path | Files | What it holds |
|---|---|---|
| `reports/integrated/`, `reports/review/packets/`, `reports/review_package*/`, `reports/*.json` | 469 | Generated reports with VCI-derived figures and AI drafts |
| `analysis_answers/` | 188 | AI answer files quoting VCI-derived figures (fact sheets) |
| `demo/viet_equity_demo.db` | 1 | VCI statement lines for 17 audit-verified company-years. **Owner decision 2026-12-01: included in the public copy** so the app can be run; removed if the data owner objects. |
| `docs/api/samples/` | 16 | API responses with figures |
| `docs/archive/*.csv`, `docs/archive/*.json` | 13 | Review queues (VnExpress headlines), coverage inventories, AI audit sheets |
| `docs/images/*.png` | 8 | Screenshots that show figures (low risk; owner's decision) |

No code imports these files (checked with `git grep`): the public copy runs and its tests use temporary databases.
The figures in `evidence/` are quotes from companies' own published annual reports (public documents) and can stay.

## Checked clean

- No API key, password, token or private key in tracked files; `.env.example` holds only variable names.
- No `*.db` other than the demo database was ever committed; `logs/` (beta passwords) is git-ignored.
- `finance_src.txt` is git-ignored (it exists in old commits: a vnstock source excerpt, not a secret).
- Author email `quocnguyentran09@gmail.com` appears in every commit (owner chose to show it).

## Owner decisions (2026-12-01)

- Public snapshot repository `tr-qnguyen/viet-equity-showcase`; this working repository stays private.
- Code under the MIT licence; screenshots and the demo database included; everything else in the table above left out.
