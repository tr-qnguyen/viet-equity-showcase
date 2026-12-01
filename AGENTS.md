# AGENTS.md — Viet Equity

> Project-level instructions for Codex. This file is an initial handover, not proof that every listed detail is still true. The repository itself is the source of truth. Verify the current files, database schema, tests, and Git state before relying on any provisional detail below.

## 1. Project purpose

Viet Equity is a Python project for collecting, storing, validating, calculating, and screening financial information about Vietnamese listed companies. The intended outcome is a transparent, maintainable financial-analysis tool that can support learning, portfolio research, and a credible software/FinTech CV project.

The project should help a user understand *why* a company receives a metric, score, or screening status. Do not present screening output as a guaranteed buy/sell recommendation.

## 2. Working rules — important

1. **Inspect before editing.** Read the relevant files and trace the full call path before proposing or changing code.
2. **Plan first.** For any task involving more than a small, isolated change, summarize the current behavior, proposed change, affected files, risks, and tests before implementation.
3. **Preserve existing behavior.** Do not rewrite modules, restructure the project, rename public functions, or change established workflows just to make the code look cleaner.
4. **No unapproved destructive actions.** Never delete files, reset/revert Git changes, overwrite backups, drop tables, clear data, or run destructive database commands unless the user explicitly requests that exact action.
5. **Protect the real database.** Treat `data/financial_data.db` as valuable user data. Inspect it read-only. Never use it as a test database. Tests must use temporary databases or isolated fixtures.
6. **No silent schema changes.** Do not change table names, columns, constraints, keys, or stored data formats without explaining the migration need, backward-compatibility impact, backup/rollback plan, and receiving explicit approval.
7. **Small, reviewable changes.** Prefer focused changes in the smallest number of files. Avoid unrelated refactors and unnecessary new dependencies.
8. **Test old workflows.** A new feature must not break data ingestion, database operations, calculations, validation, screening, reports, or other existing flows.
9. **Do not invent facts.** Distinguish verified behavior from assumptions, missing data, and recommendations. Cite the exact file/function/table that supports technical claims.
10. **Explain clearly.** The user is learning Python, SQL, and software engineering. Explain important changes in direct, beginner-friendly language, including input, output, side effects, and why the change is needed.
11. **Do not expose secrets.** Never print, copy, or commit API keys, passwords, tokens, account credentials, or private environment values. Do not inspect `.env` contents; check only whether such a file exists and whether its keys are referenced in code.
12. **Ask before network or paid operations.** Do not trigger large `vnstock` downloads, external API calls, paid model calls, or long-running data pipelines unless they are clearly required and the user has approved them.

## 3. Project map (verified 2026-11-19 by a read-only audit)

Environment: Python 3.13.15 in `.venv`; vnstock 4.0.5, vnai 2.5.6, pandas 2.3.3, numpy 2.2.6. There is no `requirements.txt` / `pyproject.toml`. Tests use `unittest` (pytest is not installed). Git: one commit on `main`.

| File | Status | Responsibility |
|---|---|---|
| `config.py` | IMPLEMENTED | `DB_PATH`, `LOG_FILE`, 50 tickers in `COMPANIES`, VCI/`year`/`vi` settings, item maps (`BALANCE_SHEET_MAP`, `INCOME_STATEMENT_MAP`, `CASH_FLOW_MAP`), `FINANCIAL_INSTITUTION_TICKERS` (21: banks, securities firms, BVH). Creates `data/` and `logs/` on import. |
| `main.py` | IMPLEMENTED | Runs ingestion → calculation → screening. Network + production DB writes. Never use it as a test. |
| `data_ingestion.py` | IMPLEMENTED | `ingest_financial_data(symbols, db_path)`: fetches 3 statements per ticker, validates, then in one transaction **deletes ALL rows of the ticker** and inserts the new ones. Paces requests (3.2 s) and retries vnai rate-limit exits. |
| `database.py` | IMPLEMENTED | Connections, `read_table`, `delete_ticker_rows`, `init_ratios_table` (additive migration, PK ticker+year), `replace_ratios_for_ticker`, `delete_ratios_for_ticker`. |
| `calculation_engine.py` | IMPLEMENTED | `run_calculation_engine`: margins, ROE/ROA, liabilities/equity, Altman Z'' and Piotroski (non-financial only). Exact item matching only. |
| `stock_screener.py` | IMPLEMENTED | `run_screen` (read-only via `PRAGMA query_only`), `export_screening_csv`. |
| `data_validator.py` | IMPLEMENTED | `validate_database` (read-only findings). Not called by `main.py`; no CLI. |
| `company_report.py` | IMPLEMENTED | `build_company_report(s)`, `to_json`, CLI `main()`. Read-only JSON report. Company-profile fields are placeholders (`not_available`). |

Tests (`tests/`):
- `test_calculation_engine.py`, `test_company_report.py` — isolated (in-memory / temporary SQLite). Safe to run.
- `test_existing_workflows.py`, `test_existing_workflows_smoke.py`, `test_data_ingestion_rate_limit.py` — use temporary DBs, but **import the real vnstock** (the stub applies only when vnstock is missing). Do not run them until vnstock is stubbed unconditionally; see the vnstock note below.

Verified commands (run from the repository root):

```
.venv/Scripts/python.exe -B -m unittest tests.test_calculation_engine -v   # 9 tests, OK
.venv/Scripts/python.exe -B -m unittest tests.test_company_report          # 122 tests, OK (2 skipped)
```

Paths:
- `data/financial_data.db` — production database (protect it).
- `logs/pipeline.log` — pipeline log (written by `main.py`).
- `data/stock_screening.csv` — written by `main.py`. Note: `stock_screener.DEFAULT_OUTPUT_PATH` is `reports/stock_screening.csv` (inconsistent; not yet resolved).
- `reports/company_reports.json`, `reports/data_validation.csv` — older generated outputs (5 tickers), not refreshed for the current DB.
- `backups/financial_data_pre_profile_*.db` — byte-identical copies of the current production DB (sha256 file included). They contain no company-profile data.
- `data/financial_data_backup_*.db` — older 5-ticker databases. Root `financial_data.db` — empty stray file (no tables). Do not delete any of these without approval.

vnstock import side effects (verified in `.venv` source, 4.0.5 / vnai 2.5.6): `import vnstock` (triggered by `import data_ingestion` or `import main`) calls PyPI for an update notice and starts a background thread that writes `AGENTS.md` into the **current working directory** and creates instruction files in the user's home folder if missing. There is no opt-out setting. The owner deleted the root `AGENTS.md` intentionally: do not restore it, and expect vnstock to recreate it whenever it is imported from the repository root.

Not present in the code: Ollama/Gemma or any LLM, web UI, industry/supplier relationships, company-profile ingestion.

## 4. Data and business logic (verified) and owner decisions

Source: vnstock `Finance(symbol, source="VCI")`, `period="year"`, `lang="vi"`. In vnstock 4.0.5 the VCI client returns at most 4 periods (no public `limit`), sends no statement-scope parameter, drops response metadata, and with the default `dropna=True` fills missing values with 0. A stored exact 0 may therefore be missing data.

Schema (`data/financial_data.db`):
- `balance_sheet`, `income_statement`, `cash_flow`: long layout `item, item_en, item_id, year, value, ticker`; no key, index or scope column. `item_id` is not unique per ticker/year (vnstock builds it from the English label), so duplicate rows are expected. None of the duplicates touch an item the engine uses.
- `financial_ratios`: PRIMARY KEY (ticker, year); ratios, `altman_z_*`, `piotroski_f_score`, `piotroski_criteria_evaluated`, `computed_at`.
- Coverage at audit time: 50 tickers × FY2022–2025 in every table.

Current calculations (as implemented):
- Net profit = `net_profit_loss_after_tax` (total, including minority interests); equity = `owners_equity` (includes minority interests).
- ROE/ROA = net profit ÷ average equity/assets when the prior year exists, otherwise year-end. Which basis was used is not stored.
- Margins and liabilities/equity are calculated only for non-financial companies.
- Altman is the Z'' variant (6.56/3.26/6.72/1.05, zones >2.6 / <1.1). Financial institutions get status `not_applicable_financial_institution`.
- Piotroski score = sum of the evaluable signals; always read `piotroski_criteria_evaluated` with it. Its leverage signal uses long-term liabilities, not debt.
- Screener (`stock_screener.DEFAULT_THRESHOLDS`): net-income growth ≥ 10% (prior year must be > 0), ROE ≥ 15%, liabilities/equity ≤ 2.0 (not applied to financial institutions). Statuses: `PASS`, `FAIL`, `NOT_EVALUABLE`, `NOT_APPLICABLE`; FAIL outranks NOT_EVALUABLE.

Owner decisions (2026-11-19) — **decided, NOT yet implemented**; each needs an approved plan:
1. Keep all historical fiscal years. Refresh must replace data by ticker + fiscal year only, never delete years missing from vnstock's rolling window, and never create duplicates.
2. ROE = profit attributable to owners of the parent ÷ average equity attributable to owners of the parent. Net-profit growth uses the same parent definition. Never mix total and parent profit; if the parent field is unavailable the metric is NOT_EVALUABLE with a reason. Verify mappings before changing formulas.
3. Consolidated statements are the default. Statement scope must be recorded explicitly (CONSOLIDATED / SEPARATE), and scopes must never be mixed within one time series. The current pipeline does not record scope: it is UNKNOWN for all stored rows.
4. Priority: retention → mapping/calculation correctness → scope handling → validation and tests → only then Company Profile / LLM work.

UNKNOWN: value unit (VND vs millions); whether VCI returns consolidated or separate statements for each ticker; the true meaning of the bank `minority_interest` income-statement line (it does not reconcile for 7 banks).

Financial metric definitions must be explicit. Pay attention to units, fiscal year, consolidated vs. parent-only statements, missing values, negative denominators, restatements, and financial-sector exceptions.

## 5. Data and database safety

- Use a read-only SQLite connection for inspection, for example a URI with `mode=ro`.
- Do not run ingestion or calculation pipelines against the production database merely to test a code change.
- Do not change or delete rows as part of a review.
- For database tests, create a fresh temporary database with a minimal schema or use the project's existing test fixtures after verifying their isolation.
- Before suggesting a schema change, identify all SQL queries, data-access functions, reports, exports, and tests that depend on the affected schema.
- Never assume an empty query result means the database is broken; check symbol, period, report type, units, and coverage first.

## 6. Python and code-quality expectations

- Follow the style already used in the repository unless there is a concrete reason to change it.
- Prefer clear names, straightforward control flow, and functions with focused responsibilities.
- Avoid compressed one-liners, unnecessary abstraction, speculative frameworks, and excessive comments.
- Add type hints where they improve clarity and are consistent with the surrounding code.
- Handle expected errors explicitly; do not hide failures with broad `except Exception: pass` blocks.
- Keep configuration, business logic, persistence, and presentation separated where the current architecture allows it.
- Avoid adding a new dependency for a task that can be handled reliably with the standard library or existing dependencies.
- Do not alter dependency versions without explaining compatibility and environment impact.

## 7. Tests and verification

Before running tests:

1. Inspect the test code and fixtures to determine whether they touch the real database, network, or external services.
2. Confirm that test data is isolated and disposable.
3. Run the narrowest relevant test first, then the broader regression suite if safe.

After a change, report:

- Exact files changed.
- What changed and why.
- Tests/commands executed.
- Test results, including skipped or unrun tests.
- Known limitations and any manual verification still required.

Never claim a test passed if it was not executed. Never claim full coverage based only on one passing test file.

## 8. Current and possible future directions

None of the items below exist in the code (verified 2026-11-19). They are PLANNED and come after the correctness work in §4. They must not be treated as implemented requirements unless the user confirms them:

- More informative company reports and company-level context.
- Local LLM experiments using Ollama / Gemma, potentially to help interpret company information or analysis.
- A web interface to compare companies in the same industry.
- Industry relationships such as suppliers, customers, and key input materials, to put company financial metrics into business context.

For any AI/LLM feature, separate deterministic financial calculations from generated explanations. The model must not invent financial figures, and generated commentary should be traceable to stored data or clearly labeled external context. Do not send private database contents to an external service without explicit approval.

## 9. Required response format for engineering tasks

For a feature, bug fix, or refactor, structure the response as:

### A. Current behavior
What the code does today, with file/function references.

### B. Problem and cause
The verified issue, its root cause, and any uncertainty.

### C. Proposed plan
Small steps, affected files, compatibility risks, and test strategy.

### D. Implementation
Only after approval when the change is material. Keep the patch focused.

### E. Verification
Commands run and actual results. State clearly what was not tested.

### F. Handover
What the user should review next and any decisions still needed.

## 10. Source-of-truth rule

When this file conflicts with the actual source code, tests, database schema, or explicit user instructions, do not guess. Identify the conflict, explain which evidence is current, and ask for a decision before making a risky change. Update this file only after the current behavior has been verified.
