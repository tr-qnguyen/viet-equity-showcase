# Frontend data contract (API v1)

Server: `uvicorn --app-dir src viet_api:app` (FastAPI, read-only). Interactive docs at `/docs`, machine contract `docs/api/openapi.json`, one real sample per endpoint in `docs/api/samples/`. Dependencies pinned in `requirements-api.txt`. CORS: set `VIET_API_CORS_ORIGINS` (comma-separated origins); the default allows none.

## One envelope for everything
```json
{"status": "OK | PARTIAL | MISSING | NOT_AVAILABLE | BLOCKED", "data": ..., "meta": {...}, "notes": ["..."]}
```
Missing data is a **status**, never an HTTP error and never a fake number: `data` keeps the same shape, values are `null` and carry `status` / `reason`. Show `status` and `notes` next to every block. Errors (unknown ticker 404, invalid parameter 422) all look like `{"error": {"code": "NOT_FOUND | INVALID_REQUEST", "message": "..."}}`.

| status | meaning for the UI |
|---|---|
| OK | stored and checked |
| PARTIAL | stored with known gaps, or a draft nobody has reviewed |
| MISSING | nothing stored yet |
| NOT_AVAILABLE | no source that may be used (licence / owner decision) |
| BLOCKED | the source exists but cannot be read |

## Endpoints (all GET, prefix `/api/v1`)
| path | content |
|---|---|
| `/health` | liveness, version, universe size |
| `/companies?framework=&exchange=&q=&limit=&offset=` | company master list (50 tickers), paginated |
| `/companies/{t}` | master row: name, exchange, framework, ICB sector / sub-industry |
| `/companies/{t}/profile` | VCI profile + official-document evidence (with verification status) |
| `/companies/{t}/financials?kind=annual\|interim&statement=&year=&limit=&offset=` | statement lines. Annual rows are FY; interim rows carry fiscal_period (Q1-Q4, H1, 9M), `basis` (POINT_IN_TIME / STANDALONE / CUMULATIVE), audit_status, source_url, document_sha256, page, printed_row |
| `/companies/{t}/metrics` | calculated metrics per year with status + sector metrics (banks, brokers) + data-quality summary |
| `/companies/{t}/valuation` | market cap, P/E, P/B, P/S, EV/EBITDA with status; NOT_AVAILABLE until a licensed price + share count is imported |
| `/companies/{t}/industry` | framework, ICB levels, business model, products, revenue / cost drivers (curated pack, quotes) |
| `/companies/{t}/peers` | peer groups (framework groups; see the caveat in `notes`) |
| `/companies/{t}/relationships` | customers / suppliers / inputs quoted from official documents; `relationships_status` FOUND / NOT_FOUND_IN_REVIEWED_SOURCES / UNKNOWN |
| ~~`/companies/{t}/news`~~ (removed 2026-12-01) | curated events in sections company / industry / macro / long_term, each with explanation, channel, materiality, sources, display_permitted |
| `/companies/{t}/developments` | projects / contracts / capacity with stage history and page-verified sources |
| `/companies/{t}/analysis` | AI draft by dimension; every item cites fact ids; `meta.publishable` is false and `needs_human_review` true until the owner reviews |
| `/companies/{t}/coverage` | status of every domain for one company |
| `/coverage` | the same matrix for all 50 companies |

## Rules the frontend must follow
1. Do no financial arithmetic: every ratio, growth, multiple is computed server-side with its inputs.
2. Never show an AI item as a published statement while `meta.publishable` is false: label it "draft, not reviewed".
3. Show `scope` (CONSOLIDATED / SEPARATE / UNKNOWN) and `period` with every statement value. Annual scope is UNKNOWN in the production data unless stated; never compare an annual value with an interim one.
4. `display_permitted: false` on a news item means the source does not allow public display: show title and link only inside the owner's private app.
5. Units: statement values are VND (annual: "as stored" by VCI; interim: converted to VND). Convert to billions in the UI only.

## Additions (2026-11-24, data quality sprint)
- `/companies/{t}/financials` (annual): every row has `scope` (CONSOLIDATED only where `scope_evidence` proves it for that fiscal year; otherwise UNKNOWN) and `verification` SCOPE_VERIFIED / SCOPE_UNVERIFIED; `meta.reconciliation` lists known mismatches against audited statements (e.g. VHM FY2025, status MISMATCH_CONFIRMED_BY_TWO_OFFICIAL_SOURCES). Interim rows: `verification` is VISUALLY_VERIFIED, IDENTITY_VERIFIED or TEXT_LAYER_VERIFIED; periods Q1-Q4, H1, 9M; flow values of H1 / 9M are CUMULATIVE.
- `/companies/{t}/relationships`: each item has `type` (OWNERSHIP, CUSTOMER, SUPPLIER, INPUT_MATERIAL, STRATEGIC_PARTNER, OTHER_RELATIONSHIP), `verification` (VERIFIED / UNVERIFIED) and `review_reason`; `data.supply_chain_edges` holds only VERIFIED customer / supplier / input-material links: draw the Supply Chain Map from it, never from `relationships`. Ownership is a separate category.
- `/companies/{t}/analysis`: `meta.freshness` = `fact_sheet_current` (the draft's fact sheet equals one rebuilt from production now) and `inputs_not_in_fact_sheet` (newer verified data the draft has not seen). Still `publishable: false`, `needs_human_review: true`.
- `/companies/{t}/developments`: each source has `publication_date_status` STORED / EVIDENCE_ONLY (date or month found in the document or its URL, not proven as a disclosure date) / MISSING, and `publication_date_evidence`.
- `/companies/{t}/news`: `meta.source_license_status` per source (RESEARCH_ONLY or LICENSE_REVIEW_REQUIRED); no source may be displayed, every item has `display_permitted: false`.
- `/companies/{t}/peers`: `data.framework_groups` (broad) and `data.comparable_group` (framework + ICB level 4, banks split by state control; `confidence` LOW; `status` NO_COMPARABLE_PEER_IN_UNIVERSE when alone).
- `/coverage`: new domain `reporting_scope` (PARTIAL when proven for FY2025, UNKNOWN otherwise).

## Addition 2026-11-25 (backward compatible)
`/companies/{t}/analysis` adds `data.sections` (2026-11-30, `company_analysis.py`, deterministic, no model): `sections.{financial, risks, trends, competitive_position, business, peer_context}`, `sources` (every cited evidence id: type, tier, file, page, url, period, excerpt), `signature` (same data = same signature), `unresolved_evidence` (always empty). Statuses: section COMPLETE / PARTIAL / NOT_EVALUABLE; risk category OBSERVED / POTENTIAL_ONLY / NO_SIGNAL / NOT_EVALUABLE; competitive dimension EVIDENCE_COMPANY_CLAIMED / QUANTITATIVE_SIGNAL_ONLY / NOT_EVALUABLE; `moat_conclusion` always NOT_DETERMINED. Dimension `status` now keeps `not_applicable` / `not_evaluable` when there is no AI item. Details: `docs/archive/analysis_engine_completion_20261130.md`.

`/companies/{t}/analysis` adds `data.data_context` (live, read-only): `annual[year]` = `class` (verified / partially_verified / unverified / invalid), `scope`, `statement_coverage` (per statement: MATCHED_MATERIAL / PARTIAL / MISMATCH / NOT_RECONCILED), `ratio_states`, `problems`, `caveats`, `evidence` (document id, page, status); `interim` (stored quarterly / half-year / nine-month periods with basis; never part of annual facts; an empty list means missing, not zero); `developments`; `warnings`. `meta.freshness` adds `decision` (KEEP / KEEP_WITH_NOTICE / HOLD / REGENERATE_NOW), `readiness_invalid_years` and `items_on_invalid_inputs` (AI item ids resting on an invalid year: hide or flag them). Existing keys are unchanged; `data.fact_sheet` never contains `context`.

## Addition 2026-11-30 (third pass): English display fields
`data.sections` uses schema `company-analysis-2`: the text is English and the keys are `title` / `note` / `evaluation` / `meaning` / `status_label` (they were `*_vi`). English display fields have been added alongside the Vietnamese ones, which stay the validated source:
- `/analysis`: `fact_sheet.findings_en`, `fact_sheet.facts[*].label_en`, `limitations_en`.
- `/metrics`: `sector_metrics.by_year[y][m].label_en` / `definition_en`.
- `/developments`: `[*].en` and `current_status.label_en`.
- `/industry`: `icb.icb_name_lv*_en`, `curated_profile_en`.
- `/companies`: `name` is now English, with `name_vi` holding the Vietnamese legal name; `sector` and `sub_industry` are English.
Details are in section 7 of `docs/archive/analysis_engine_completion_20261130.md`.

## Addition 2026-11-30 (valuation, event threads)
- `GET /companies/{t}/valuation-inputs`: the stored base-year values with their source, derived lines, history ratios, share-count suggestions, flags and `fingerprint`.
- `POST /valuation/compute` and `POST /valuation/export.xlsx`: the only POST routes. They are stateless: nothing is written. Invalid input returns 422 `{"error": {"code": "INVALID_VALUATION", "problems": [{field, message}]}}`.
- The valuation arithmetic runs on the backend (`valuation_engine.py`); the frontend only collects inputs and displays the result (rule 1 above still holds).
- `GET /companies/{t}/event-threads`: event threads with `current`, `history`, `flags` (OVERDUE / SUGGEST_CLOSE / UNCONFIRMED, computed when read) and `news_event_ids`.
- `/companies/{t}/news` meta adds `last_collected_at` and `collection` (weekly).
Details are in `docs/archive/valuation_and_events_implementation_20261130.md`.
