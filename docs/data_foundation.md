# Data foundation (updated 2026-11-22, store schema 2)

Status: **the infrastructure is built and tested, but data coverage is still blocked by source authorization.**

- **What the code can hold:** every data domain the analysis needs, with provenance, versions and explicit statuses. That includes material news and company developments.
- **What is loaded (staging copy only):**
  - the annual statements already held locally;
  - 5 World Bank macro series;
  - 11 company developments (HPG, VNM, FPT), each quote verified on its page of the official annual report;
  - one live collection of the VnExpress business RSS feed.
- **Everything else:** `MISSING`, with its reason, until the owner obtains an authorized source (sections 3 and 8).

## 1. Architecture and data flow

```
sources (authorized only)            store (separate SQLite, refuses data/financial_data.db)        outputs
---------------------------          ------------------------------------------------------          -------
SSI FastConnect (key)      --\       raw_payloads (hashed, append-only)                         bundle (foundation-bundle-2)
World Bank API             ---> adapters -> canonical tables (statements v., prices, actions,    -> analysis phase (Claude)
curated packs (filings)    --/        shares, company records, macro)                           coverage matrix (CSV)
legacy DB (read-only)                 statement_periods (status / basis / audit)               change queue (deterministic
                                                                                                 vs AI review)
RSS (VnExpress, personal) --> news pipeline -> news_candidates (every item + decision + reasons)
curated headlines         -/   (filter, entities, dedup, rules, AI, validation)
                                    -> news_events / sources / links / classifications / reviews -> curated feed (news-feed-1)
developments packs (PDF quotes) -> foundation_projects -> developments + append-only status   -> company section
                                                          history + sources + per-ticker reviews (developments-section-1)
Windows Task Scheduler (hourly + logon) -> foundation_scheduler run-due -> job_state / job_runs (watermarks, catch-up)
```

| File | Responsibility |
|---|---|
| `foundation_store.py` | **Separate SQLite store.** It refuses the production DB (`data/financial_data.db`). Contents: raw payloads, versioned statement values, price revisions, corporate actions, shares, company records, news storage, macro, peers, runs, coverage, change log. **Schema 2 adds:** news intelligence tables, developments with append-only status history (enforced by triggers), and scheduler state. |
| `foundation_periods.py` | **Reporting periods.** Evidence-based quarterly basis, de-cumulation, TTM, YoY / QoQ. |
| `foundation_market.py` | **Market data.** Price adjustment from corporate actions (RAW input only) and valuation multiples, each with a status. |
| `foundation_sources.py` | **Adapters.** VCI (UNAUTHORIZED: refused), SSI FastConnect, World Bank, curated packs, and a read-only legacy import. |
| `foundation_update.py` | **Orchestration CLI.** Commands: ingest, coverage (20 domains, with permission and last-updated columns), change queue, bundle. |
| `foundation_news.py` | **News intelligence pipeline.** Steps: RSS collector, filter, entities, dedup, rules, model-independent AI classification, validator, curated feed, human review, statistics. |
| `foundation_projects.py` | **Company developments.** Curated packs, fail-closed checks, lifecycle rules, append-only history, and the beginner-friendly company section. |
| `foundation_scheduler.py` | **Local scheduler.** Due slots, missed-slot catch-up from watermarks, backoff, blocked sources, crash and lock recovery, health check, and the Windows Task Scheduler XML. |
| `data_sources/providers.json` | **Provider registry.** 14 providers. For each: authorization state, the 6 permissions, licence quotes, and evidence URLs. |
| `data_sources/news_sources.json` | **News source registry.** The registered news sources with their permissions; the collector refuses anything not allowed. |
| `data_sources/news_entities.json` | **News reference data.** Company aliases, 24 sub-industries with ticker → channel, and 9 macro topics with exposures. Analytical; needs owner review. |
| `data_sources/schedule.json` | **Job definitions.** 6 jobs. |
| `data_sources/universe.json`, `macro_series.json` | **Universe and macro.** The 50 current + proposed 60 tickers (unchanged), and 17 macro series. |
| `evidence/developments_fy2025.json` | **Real developments pack.** 11 developments with sources, plus 3 per-ticker reviews (HPG, VNM, FPT). |
| `tests/test_foundation.py`, `tests/test_foundation_intel.py` | **Tests.** 40 + 31 tests. |

Nothing here changes:
- the production database;
- `config.py`, `main.py` or the existing pipeline;
- `financial_analysis` or its packet interfaces.

## 2. Rules the code enforces

### Data values

- **Missing stays missing.**
  - A period that cannot be proven is `UNVERIFIED` and gets no values.
  - A development figure without a supporting quote is `UNAVAILABLE`.
- **Scope, period and basis are never mixed or assumed.**
  - The quarterly basis is detected from the data itself.
  - UNKNOWN quarters give no TTM.
- **Restatements create a new version.** The old version is kept, and the change is logged as material.
- **Prices are adjusted only from RAW input.** A provider-adjusted series is never adjusted again.

### News

- **Only material, relevant events reach the user-facing feed.** Every rejected candidate keeps its reason.
- **A named company is linked only to itself.**
- **Industry news follows the explicit sub-industry lists.** Matching keeps Vietnamese diacritics ("sửa" is not "sữa"), and industry keywords are industry-wide terms.
- **Macro news is linked only to tickers listed as exposed.** If an industry also matched, the macro links are restricted to that industry's tickers.
- **The model cannot change the facts.** It may not:
  - add tickers or channels;
  - raise the confirmation level;
  - introduce numbers that are not in the source;
  - give advice.
- **Uncertain items are never curated automatically.**
  - Low confidence or a rumour → `NEEDS_REVIEW`.
  - No model available → `PENDING`. Nothing is curated without a model or a person's review.

### Developments

- **Status history is append-only.** It is enforced by triggers and by the loader.
- **Lifecycle:**
  - dates never go backwards;
  - CANCELLED and COMPLETED are final;
  - a stage never moves back.
- **Numbers must come from quotes.** Every number in the Vietnamese explanation must appear in that development's quotes.

### Change queue and coverage

- **Prices never queue AI work.** A daily price update is not a material change.
- **Material changes are logged.** These are: a new development status, a restatement, a new corporate action, and material news categories.
- **"Reviewed, zero qualifying" is not "never searched".**
  - Reviewed with no results: `PARTIAL`, with the reason "zero qualifying".
  - Not reviewed: `MISSING`.

## 3. Sources and licensing (`data_sources/providers.json`, `news_sources.json`)

Authorization states:
- AUTHORIZED
- REQUIRES_CREDENTIALS
- REQUIRES_CONTRACT
- REQUIRES_WRITTEN_CONFIRMATION
- UNAUTHORIZED
- UNVERIFIED

Every provider also has 6 permissions:
- access
- automated_collection
- local_storage
- derived_metrics
- public_display
- redistribution

Having access to an API is never treated as permission to redistribute; a test checks this.

| Need | Source | Finding (2026-11-22) | State |
|---|---|---|---|
| Statements, prices, events, ownership, news | **VCI via vnstock 4.0.5** | Works technically, but it uses undocumented endpoints and the vnstock licence grants no data rights. See the decree text below. | **UNAUTHORIZED** (not used) |
| Daily prices (raw + adjusted), listed shares | **SSI FastConnect Data** | Official API, adapter written. Needs the owner's account and key, plus written confirmation of storage, derived metrics and public display. | **REQUIRES_WRITTEN_CONFIRMATION** |
| Exchange data, disclosures | **HOSE / HNX** | hsx.vn returned only a script shell; hnx.vn failed TLS verification. Terms not read. | UNVERIFIED |
| Fundamentals feed | **FiinGroup** | Contract product. | REQUIRES_CONTRACT |
| Scope, audit, segments, developments | **Company filings** | Statutory disclosures; curated packs with page-verified quotes. | AUTHORIZED (manual) |
| Macro | **World Bank API** | 5 series loaded. YES only for CC BY 4.0 datasets. | AUTHORIZED, check per series |
| Policy rate, FX, CPI | **SBV / GSO** | No API found. No reuse terms on sbv.gov.vn; gso.gov.vn failed TLS verification. | AUTHORIZED (manual) |
| Oil / gas | **EIA** | Public domain; needs a free key. | REQUIRES_CREDENTIALS |
| Business news | **VnExpress RSS** | Terms quote: "Các nguồn kênh tin được cung cấp miễn phí cho các cá nhân và các tổ chức phi lợi nhuận". Asks for attribution and may ask you to stop at any time. **Collected for the personal local trial only**; `display_permitted = false`. | REQUIRES_WRITTEN_CONFIRMATION |
| News | **Vietstock RSS** | Feeds exist; no terms found. Refused by the collector. | UNVERIFIED |
| News | **CafeF** | No RSS and no terms link found. | UNVERIFIED |

**Decree 363/2026/NĐ-CP.** The official gazette could not be reached:
- the vanban.chinhphu.vn search is a postback form;
- vbpl.vn returned a script shell;
- congbao.chinhphu.vn had no searchable listing.

The text below was read from the **third-party transcription on luatnguyen.vn** (issued 19/09/2026, signed by Hồ Quốc Dũng; luatvietnam.vn shows the same header).

- **Art. 13 khoản 3:** "Phạt tiền từ 80.000.000 đồng đến 100.000.000 đồng đối với một trong những hành vi sau đây:"
  - **điểm c:** "Sử dụng kết nối dữ liệu, giao diện lập trình ứng dụng (API) dữ liệu, nền tảng chia sẻ dữ liệu để thu thập, sao chép, trích xuất dữ liệu trái phép."
- **Art. 13 khoản 5 điểm c:** "Buộc xóa, tiêu hủy dữ liệu đã thu thập, sao chép, trích xuất trái phép..."
- **Art. 6 khoản 2:** "Mức phạt tiền đối với tổ chức bằng 02 lần mức phạt tiền đối với cá nhân."
- **Art. 2** applies to Vietnamese and foreign bodies, organisations and individuals.

**The decree text I read does not define "trái phép".** Whether calling an undocumented endpoint without the data owner's permission counts as "trái phép" depends on the Luật Dữ liệu 60/2024/QH15 and on the data owner's terms. This **needs confirmation by a lawyer**. The VCI block stays in place until then.

## 4. Coverage (staging copy 2026-11-22: 72 tickers x 20 domains; full matrix in the appendix)

The CSV columns are: ticker, domain, status, earliest, latest, periods, source, **permission**, update_frequency, **last_updated**, reason.

| Domain | Status |
|---|---|
| Annual statements | **PARTIAL** for 50 tickers (FY2022-2025: 4 years, the target is 5); **MISSING** for the 22 new proposed tickers |
| Quarterly, semiannual, scope, audit, prices, corporate actions, shares, ownership, management, subsidiaries, insider, raw news, valuation inputs | **MISSING** for all 72 tickers: no authorized source run |
| Material news | **PARTIAL** for all 72 tickers: only 1 feed searched, once. **0 curated events**: 17 candidates are PENDING because no local model was running |
| Company developments | **PARTIAL** for 3 tickers (HPG 5, VNM 3, FPT 3); **MISSING** for 69 tickers: not reviewed |
| Official documents | PARTIAL for 5 tickers |
| Segments | PARTIAL for 4 tickers |
| Peers | PARTIAL for 70 tickers |
| Macro links | PARTIAL for 50 tickers |

## 5. Runbook

```
# store
python src/foundation_update.py init --db <staging>/foundation.db
python src/foundation_update.py load-config --db <staging>/foundation.db
python src/foundation_update.py ingest --db ... --source legacy --legacy-db <refreshed copy> --universe union
python src/foundation_update.py ingest --db ... --source worldbank --dataset macro_annual
python src/foundation_update.py coverage --db ... --legacy-db <refreshed copy> --csv coverage.csv
python src/foundation_update.py changes --db ... [--mark-processed]
python src/foundation_update.py bundle --db ... HPG
# news
python src/foundation_news.py collect --db ... --source vnexpress_kinh_doanh [--classify --audit-log logs/llm_audit/news.jsonl]
python src/foundation_news.py ingest-file --db ... headlines.json         (curated disclosures / IR / press: same pipeline)
python src/foundation_news.py classify --db ... --limit 10                (local Ollama; events stay PENDING without it)
python src/foundation_news.py review --db ... <event_id> HIGH --note "..." --reviewer owner
python src/foundation_news.py feed --db ... --ticker HPG
python src/foundation_news.py stats --db ...
# developments
python src/foundation_projects.py load evidence/developments_fy2025.json --db ...   (needs pdftotext on PATH + local PDFs)
python src/foundation_projects.py show --db ... HPG
# scheduler
python src/foundation_scheduler.py status --db ...
python src/foundation_scheduler.py run-due --db ... [--dry-run]
python src/foundation_scheduler.py run prices_daily_ssi --db ...           (manual run of one domain)
python src/foundation_scheduler.py task-xml --db <staging>/foundation.db --out task.xml
schtasks /Create /TN "VietEquity Foundation" /XML task.xml             (owner step; not installed by the code)
```

### Curated headline format

A JSON list of objects:
- `source_id`: one of the `curated_*` sources
- `title`
- `url`: must be https
- `published_at`
- `summary`: optional
- `publisher`: optional

### How the scheduler behaves

- **Triggers:** the Windows task runs `run-due` every hour and 5 minutes after logon. `StartWhenAvailable` runs a start that was missed while the computer was off.
- **Catch-up:** each job compares its latest slot with its last success. Several missed slots give **one** catch-up run.
  - Prices restart from the watermark minus 3 days.
  - RSS uses ETag / Last-Modified, so an unchanged feed costs one small request.
- **Backoff after failures:** 15 minutes × 2^(n-1), at most 24 hours.
- **Blocked jobs:** a job without credentials or authorization is `BLOCKED`. It is retried at the next slot and is not counted as a failure.
- **Crash recovery:** a crash leaves `running_since` set. The next run records the job as `ABANDONED` and runs it again; every unit is idempotent.
- **Stale lock:** a lock older than 6 hours is removed. Staleness is judged by age, because there is no safe PID check on Windows.

### Resource use on the ThinkPad

- One model request at a time, at most 10 per job (`num_ctx` 4096).
- The model sees only candidates that survived the deterministic filter: 17 of 60 in the live run.

## 6. Handoff to the analysis and publishing phase

**Input:** `analysis_bundle(connection, ticker)`, schema **`foundation-bundle-2`**. It contains the bundle-1 blocks plus:

- **`company_developments`** (`developments-section-1`)
  - **Section title:** "Các diễn biến quan trọng & động lực tăng trưởng tương lai".
  - **Review state:** `review_state` is FOUND, REVIEWED_ZERO_QUALIFYING or MISSING.
  - **Each development has:**
    - name, kind, location, priority, horizon, confirmation
    - current status (Vietnamese label) and full status history
    - investment / capacity / timeline: each either sourced or `UNAVAILABLE`
    - the 7 beginner answers (`what_happened`, `meaning`, `why_it_matters`, `affected_factor`, `when`, `confirmed` / `uncertain`, `risks`)
    - affected factors, milestones, risks, uncertainties
    - sources (URL, page, quote, verification) and `last_verified_at`
- **`material_news`** (`news-feed-1`)
  - **Content:** CURATED events only.
  - **Sections:** company / industry / macro / long_term, most material first.
  - **Each event has:** category (with Vietnamese label), materiality, confirmation, beginner explanation, linked tickers with channel and mechanism, original sources, and `display_permitted`.

**Rules for the model:**
- Use only values in the bundle and cite them.
- MISSING / UNVERIFIED / UNAVAILABLE stay as they are.
- A `display_permitted = false` item, or data from a provider whose `public_display` is not YES, is not publishable.

**Swapping in Claude for classification:** news classification accepts any client with `generate_json(prompt, schema, prompt_version=..., options=...)`. A Claude client only needs to implement that one method; the validator and storage stay the same.

## 7. Live integration results vs mocked tests

| What | Live (real source) | Mocked / fixtures |
|---|---|---|
| **VnExpress RSS** | 1 request on 2026-11-22, 60 items. The first run exposed 4 real defects (see below). After the fixes: 43 rejected (36 irrelevant, 7 daily price ticks), 17 candidates, 0 duplicates. | Parsing, ETag 304, 503 / URLError retry, 403 failure |
| **Developments pack** | 11 developments, 20 quotes, all VERIFIED_ON_PAGE on the real FY2025 PDFs. A reload added no statuses and changed nothing. | Fail-closed checks, lifecycle, append-only, URL_ONLY |
| **AI classification** | Not run: Ollama was not started (it is started only on the owner's request). | Fake clients: valid, low confidence, rumour, invalid JSON + retry, invalid output, transport error |
| **SSI prices / shares** | Not run: no credentials. The scheduler reports these jobs BLOCKED. | Fake adapter: catch-up, watermark, blocked, backoff |
| **World Bank** | 5 series (earlier run) | Adapter tests |
| **Scheduler** | `run-due --dry-run` on the staging store | Slots, weekend skip, catch-up, crash, stale and fresh lock |
| **Windows task** | XML generated; not installed | XML content test |

**The 4 defects found by the live RSS run** (all fixed, with tests):
1. Removing diacritics merged words ("sửa đổi" matched "sữa"), so a land-law article was linked to dairy and beer companies.
2. "TP HCM" was read as the ticker HCM.
3. Bare industry words like "ngân hàng" linked one bank's story to all 16 banks.
4. Daily gold and fuel price ticks passed the filter.

## 8. Owner actions (blockers)

1. **Legal: VCI / vnstock after 11/11/2026.**
   - Decide whether to keep using VCI / vnstock data at all; this includes `main.py`'s refresh, which uses the same endpoints.
   - Have a lawyer confirm what counts as "trái phép" under Decree 363/2026 Art. 13.3.c and the Luật Dữ liệu 2024, and check the official gazette text.
2. **Prices: SSI FastConnect Data.**
   - Use your SSI account and register for FastConnect Data.
   - Put the keys in `.env` (template: `.env.example`).
   - Get **written** confirmation of storage, derived metrics and public display.
   - Alternatively, get HOSE / HNX vendor terms.
3. **Fundamentals.**
   - Get a quote or licence (FiinGroup or similar) that covers storage, derived metrics and public display, or
   - accept curated filings instead.
4. **News sources.**
   - VnExpress: written permission is needed before showing items on a public or commercial site.
   - Vietstock / CafeF / exchanges: get their terms, or keep them refused.
   - Disclosures from HOSE, HNX and company IR enter through curated files, until an authorized feed exists.
5. **Local model for news.**
   - Start Ollama and enable the `news_classify_local_model` job, or
   - review PENDING events by hand with `review`.
6. **Developments for the 69 tickers not yet reviewed.** The schema, validator and pack format are ready; each pack needs:
   - each company's annual report saved locally (URL + SHA-256);
   - entries with page quotes.

   Without them these tickers stay `MISSING`. This document work cannot be automated without a licensed document feed.
7. **Install the Windows task** (`task-xml`, then `schtasks`) once one authorized job exists.
8. **Review the analytical lists.**
   - `news_entities.json`: aliases, sub-industry ticker lists, macro exposures.
   - `universe.json`: the proposed 60 and their frameworks. `config.COMPANIES` is unchanged.
   - The debt / D&A mapping for EV / EBITDA.
9. **Register a free EIA key**, and confirm the licence of each World Bank series and of the Pink Sheet.

## 9. Pilot sprint (2026-11-22)

### AI architecture (owner decision 2026-11-22)

Gemma / Ollama is removed. Claude (Claude Code, no paid API) is the only AI model, and it works through files that are validated before anything is stored.

| Step | Done by |
|---|---|
| Source checks, entity / ticker rules, dedup, price-tick and chatter filters, schema validation, page-verified quotes | Deterministic Python |
| News materiality, transmission mechanism, beginner explanation | Claude, via `foundation_news.py export-pending` → answers file → `import-classifications --model "claude-code (...)"` |
| Company developments research | Claude research agents, writing `evidence/developments_*.json`; `foundation_projects.py validate` must report 0 problems |

The model's answers go through the same validator. It may not:
- add a ticker or a channel;
- add a number that is not in the source;
- raise the confirmation level;
- give investment advice.

How answers are stored:
- **Only HIGH / CRITICAL is curated automatically.**
- **MEDIUM, low confidence and rumours become NEEDS_REVIEW.**
- An answer is matched to its exact prompt by SHA-256, so an answer for an older or changed prompt is never applied.

Where Gemma was removed:
- `profile_extraction.LOCAL_LLM_ENABLED = False`.
- `profile_extraction.py --llm` accepts only `never`.
- `financial_analysis.py` refuses live runs (`--facts-only` and `--replay` still work).
- The scheduler has no model job.
- `OllamaClient` stays only for replaying stored audit records.

Confirmation levels shown to users: `confirmation_level` is one of OFFICIAL_DOCUMENT, REPORTED, UNVERIFIED. It is derived from the finer value that is stored.

### News classification on the real VnExpress sample (60 items)

| Stage | Result |
|---|---|
| Deterministic filter | 37 rejected (30 no tracked exposure, 7 daily price ticks), 23 candidates |
| Gemma 4 12B, before removal (17 candidates, about 72 s each, about 10 GB RAM) | 4 curated, of which 2 were wrong (PNJ buy-back speed, a VPBank-related stake). 2 were FAILED because of validator false alarms ("khuyến nghị" by an authority; channel text copied with its rationale), both now fixed. Its confidence was uncalibrated (0.9 on wrong items). |
| Claude (23 candidates, all answers passed the validator) | **2 CURATED:** Luật Đất đai sửa đổi; ban on collecting deposits for off-plan housing. **5 NEEDS_REVIEW:** Nam Kim coated-steel plant, gold price −35 %, 0.2 % idle-land tax, PNJ executives resigning, pangasius price at a 3-year high. **16 REJECTED** |

**False negatives found in the sample and fixed:** land policy, CO2 quota fines, consumption stimulus, Dung Quất zone and exchange consolidation had no tracked exposure. New macro topics now cover them, with regression tests.

**Open issue:** the seafood industry channel for VHC is "demand", but the real mechanism is raw-fish cost.

`display_permitted` stays false: the VnExpress terms cover personal / non-profit use only.

### Local scheduler

- **Installed:** the Windows task "VietEquity Foundation", for the current user, at least privilege, without administrator rights. It runs hourly and 5 minutes after logon; `StartWhenAvailable` catches up a missed start.
- **Pilot store:** `data/foundation/pilot.db`.
- **Commands:**
  - health: `powershell -ExecutionPolicy Bypass -File scripts\foundation_health.ps1`
  - remove: `scripts\foundation_task_uninstall.ps1`
  - run log: `logs\foundation\runs.jsonl`
- **Real runs so far:**
  - The first triggered run: news OK, World Bank 5 series OK, coverage OK. Task Scheduler reported Last Result 0.
  - Hourly runs at 18:05, 19:05, 20:05 and 21:05 ICT, each doing only the jobs that were due.
- **Catch-up check** (on a copy, with the last success set 3 days back): 2 missed slots, **one** catch-up run, and the next call did nothing.
- **Jobs:**
  - The SSI jobs carry `blocked_reason` and never run.
  - There is no VCI job.
  - There is no AI job.

### Remaining access blockers (exact)

| Domain | Provider / product | What is needed | Coverage once granted |
|---|---|---|---|
| Daily prices raw + adjusted, listed shares | SSI FastConnect Data (`DailyStockPrice`, `SecuritiesDetails`) | Owner's SSI account; `SSI_FC_CONSUMER_ID` / `SSI_FC_CONSUMER_SECRET` in `.env`; SSI's **written** confirmation of storage, derived metrics and public display | Prices for 72 tickers (history depth per SSI), shares, market cap, P/E, P/B inputs |
| Quarterly / semiannual statements, scope, audit status | Licensed fundamentals feed (FiinGroup or a broker API), or curated filings | Contract or quote; otherwise a person adds audited / reviewed statements to curated packs | 20 quarters + H1 for 72 tickers |
| VCI data (statements, events, ownership, news) | Vietcap endpoints via vnstock | Owner decision plus legal opinion (Decree 363/2026 Art. 13.3.c) | Already held annual data could then be used; no new fetch until then |
| Exchange disclosures | HOSE / HNX | Terms not readable (hsx.vn script shell, hnx.vn TLS failure); vendor agreement for automated feeds | Corporate actions and disclosures for all listed tickers |
| News display | VnExpress RSS | Written permission for public / commercial display | Curated feed shown publicly |
| Oil / commodities | EIA (free key), World Bank Pink Sheet (licence) | API key; licence confirmation | Commodity series for the energy / materials frameworks |
| Scanned annual reports | GAS, NT2, DGC, ACB, VIB (image-only PDFs) | OCR tool (owner approval for a new dependency) or text versions from the companies | Developments for those tickers |


## Appendix: coverage matrix (staging copy, 2026-11-22)

Symbols:
- V verified, P partial, S stale, - missing
- MatNews / Dev: (n) = curated material events / developments stored

Universe: current = config.COMPANIES only, proposed = new, both = in both lists.

| Ticker | Universe | Framework | FY | Q | H | Scope | Audit | Px | CA | Sh | Own | Mgt | Sub | Ins | RawNews | MatNews | Dev | Docs | Seg | Peer | Macro | Val |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ACB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| ACV | both | logistics_transport | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| BCM | both | real_estate | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| BID | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| BMI | proposed | insurance | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | - | - | - |
| BMP | proposed | manufacturing_materials | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| BSR | both | utilities_energy | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| BVH | both | insurance | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | - | - | - |
| BWE | proposed | utilities_energy | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| CTG | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| CTR | proposed | technology_telecom | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| DBD | proposed | healthcare | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| DGC | proposed | manufacturing_materials | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| DGW | proposed | retail_consumer | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| DHG | proposed | healthcare | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| DPM | proposed | manufacturing_materials | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| FOX | both | technology_telecom | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| FPT | both | technology_telecom | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | P (3) | P | P | P | P | - |
| FRT | proposed | retail_consumer | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| GAS | both | utilities_energy | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| GEE | current | holding | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| GMD | both | logistics_transport | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| GVR | both | manufacturing_materials | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| HAH | proposed | logistics_transport | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| HCM | proposed | securities | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| HDB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| HPG | both | manufacturing_materials | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | P (5) | P | P | P | P | - |
| HSG | proposed | manufacturing_materials | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| HVN | both | logistics_transport | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| IMP | proposed | healthcare | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| KBC | proposed | real_estate | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| KDH | proposed | real_estate | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| KSF | current | real_estate | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| LPB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| MBB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| MCH | both | retail_consumer | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| MSB | current | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| MSN | both | holding | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| MSR | current | manufacturing_materials | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| MVN | both | logistics_transport | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| MWG | both | retail_consumer | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| NLG | proposed | real_estate | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| NT2 | proposed | utilities_energy | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| NVB | current | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| PLX | both | utilities_energy | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| PNJ | proposed | retail_consumer | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| POW | both | utilities_energy | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| REE | proposed | utilities_energy | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| SAB | both | retail_consumer | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| SHB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| SSB | current | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| SSI | both | securities | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | P | - | P | - | - |
| STB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| TCB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | P | P | P | P | - |
| TCX | current | securities | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| THD | current | holding | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| TPB | current | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VCB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VCK | current | securities | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| VEA | both | holding | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VGI | both | technology_telecom | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VHC | proposed | retail_consumer | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VHM | both | real_estate | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VIB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VIC | both | holding | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VJC | both | logistics_transport | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VND | proposed | securities | - | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| VNM | both | retail_consumer | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | P (3) | P | P | P | - | - |
| VPB | both | bank | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VPL | current | holding | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
| VPX | current | securities | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | - | - |
| VRE | both | real_estate | P 2022-2025 | - | - | - | - | - | - | - | - | - | - | - | - | P (0) | - | - | - | P | P | - |
