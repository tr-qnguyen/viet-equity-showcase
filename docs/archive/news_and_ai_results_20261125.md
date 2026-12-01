# News filter and AI analysis: results for the closed beta (2026-11-25)

## Decisions recorded (owner, 2026-11-25)
- News may be shown inside the free closed non-profit beta as headline + link + attribution only. This is NOT a licence from VnExpress (no written confirmation); `data_sources/news_sources.json` source `vnexpress_kinh_doanh`: `public_display YES`, `license_status NONPROFIT_BETA_OWNER_ACCEPTED`, `owner_decision` text. Stop for any public or commercial use.
- News refresh: once a week (not daily). Testers never see AI drafts: they see an AI sentence only after the owner gave it verdict OK / MINOR.

## News filter (this week's run, on a copy, then promoted; backup `data/foundation/pilot_before_weekly_news_20261125.db`)
- RSS (VnExpress business): 60 items received, 58 already seen, 1 new. Total candidates ever collected 130: rule filter passed 44, dropped 86.
- 44 passed candidates became 43 events. After classification by Claude (same validator as before, no new tickers / numbers / advice): CURATED 2, NEEDS_REVIEW 21 (7 MEDIUM, 14 LOW), REJECTED 20.
- Only CURATED events reach the feed. 21 events wait for the owner: `docs/archive/news_review_queue_20261125b.csv` (columns decision CURATE / REJECT / KEEP). Import with `foundation_news.py review <event_id> <MATERIALITY> --reviewer ... --note ...`.
- Filter check by reading the 86 dropped titles (my judgement, not independently reviewed): about 80 are correctly dropped (world news, gold / Bitcoin price moves, Nvidia, lifestyle, companies outside the 50). About 6 are borderline misses of sector news: net foreign selling record, "banks above 1 million billion VND of assets", an extra-high-voltage line proposal, petrol price near 19,000, pig price +30 %, government bond rate cut. The filter only matches named companies, industry channels and listed macro topics, so sector commentary without a named company is its weak point.
- Not measured: recall against a complete news set (only one RSS feed is read; one feed gives ~60 items), accuracy of the 20 REJECTED classifications beyond reading their titles.

## AI analysis
- Gate built (before: AI text was never exposed): `api_services.Services._reviewed_items` returns an AI item only if the review ledger holds a latest verdict OK / MINOR for exactly that content (fingerprint), the draft is not HOLD, and the item is not on an invalid input year. Changed text = new fingerprint = hidden. No ledger file = nothing shown. Test `tests.test_api.test_only_owner_approved_ai_items_are_shown`.
- Frontend (`frontend/src/pages/company/Analyst.tsx`): approved sentences appear under their topic with an "AI-written" chip; the rest shows a held-back count.
- Review material: `docs/archive/ai_review_v10_20261125.csv` (879 rows, 785 distinct fingerprints; 394 rows HIGH priority = interpretations or low confidence). Fill `verdict` (OK / MINOR / MAJOR / CRITICAL; note required for MAJOR / CRITICAL), then `python review_ledger.py import docs/archive/ai_review_v10_20261125.csv --reviewer "<name>"`. Ledger `reports/review/ledger.db` already holds the 785 items (no verdict).
- Quality facts about `draft_v10` (not a human judgement): validator fa-v4; 5 tickers have two documents (the API reads the latest file); most items copy figures from stored data ("Chép từ F04"), so they are checkable but add little insight beyond the rule-based findings. Whether an interpretation is useful is exactly what the review CSV asks the owner.

## Not done
- No owner review of any news event or AI item yet (nothing is shown to testers until then).
- Tunnel (owner, later).
