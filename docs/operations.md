# Operations runbook: backup, health, jobs, production replacement, human review

Commands for Windows from the repository root with `.venv\Scripts\python.exe` (written `python` below). Verified
against the code on 2026-11-22. Standard library only; no network except the `pipeline` job (VCI, like `main.py`).

> `data/financial_data.db` is real data. None of these tools writes it, except `ops_jobs.py run pipeline` with
> `--allow-production-write` (after its own verified backup). Replacing it with a candidate is a manual step (§4).

| Tool | Writes | Reads |
|---|---|---|
| `ops_backup.py` | a NEW backup file + `.sha256` (never overwrites), or a NEW restored file | the database (mode=ro) |
| `ops_health.py` | nothing | database, report store, `logs/ops`, `backups/` (all mode=ro) |
| `ops_jobs.py` | `logs/ops/ops.db`, `logs/ops/job.lock`; the `pipeline` job writes `--db` like `main.py` | |
| `ops_migrate.py` | a NEW candidate file + `.sha256` + `.migration.json` | current and source databases (mode=ro) |
| `review_ledger.py` | `reports/review/ledger.db` (append-only verdicts), a NEW CSV form | the review packet |

## 1. Backup and restore

```
python src/ops_backup.py backup --db data/financial_data.db --label pre_migration    # -> backups/financial_data_pre_migration_<time>.db
python src/ops_backup.py verify backups/<file>.db                                     # exit 1 if not ok
python src/ops_backup.py list                                                         # every backup in backups/ with its check
python src/ops_backup.py restore backups/<file>.db --to scratch_work/restored.db       # never the production path
```

- The backup uses SQLite's online backup API from a read-only connection: consistent even while another program has
  the file open (an uncommitted transaction is not included). The copy must pass `integrity_check` and have the same
  content as the source, table by table (SHA-256 of the sorted rows), before it gets its final name.
- The backup file is not byte-identical to the source (SQLite rewrites pages); compare content with
  `ops_backup.table_digests`, not with the file hash.
- Status 2026-11-22: `backups/` has 4 backups; 3 verify, `financial_data_pre_profile_20261119_104017.db` has no
  `.sha256` sidecar (it is the same content as `..._104022.db`, which has one). Nothing is ever deleted by the tool.

## 2. Health check (monitoring)

```
python src/ops_health.py --db data/financial_data.db       # exit 0 OK, 1 WARN, 2 FAIL; JSON on stdout
```

| Check | FAIL when | WARN when |
|---|---|---|
| database | file missing, not SQLite, `quick_check` not ok | |
| statement_metadata | | no metadata columns (production today), or non-ANNUAL years |
| coverage / ratios | | a tracked ticker without statements / ratios; ratios older than the statements' `fetched_at` |
| report_store | | a failed report version |
| published_artifacts | a published public file missing or its SHA-256 differs | |
| published_freshness | a published report whose input data changed (fix: `python src/report_store.py mark-stale`) | |
| published_index | index lists a file that is missing / altered / outside the store, or a report not published; a published report missing from the index | |
| job_lock / last_jobs | last run of a job `failed` or `abandoned` | a held lock; last run `partial` or still `running` |
| backups | newest backup fails verification | no backup, or the newest is older than 7 days |

Production on 2026-11-22: `WARN` (statement metadata columns missing; everything else OK).

## 3. Jobs

```
python src/ops_jobs.py run pipeline --db scratch_work/work.db                        # writes --db, calls VCI
python src/ops_jobs.py run pipeline --db data/financial_data.db --allow-production-write
python src/ops_jobs.py run backup --db data/financial_data.db
python src/ops_jobs.py run health --db data/financial_data.db
python src/ops_jobs.py history
python src/ops_jobs.py unlock <run_id>                                               # only after a hard kill
```

- `pipeline` = verified backup → ingest → calculate (only the tickers committed) → screen → company profiles →
  mark published reports stale (always) → health (always). A failed backup or ingestion stops the writing steps;
  a ticker that fails makes the run `partial`. `main.py` is unchanged and still runs on its own (without records).
- One job at a time: `logs/ops/job.lock` is created atomically. A run killed hard leaves the lock and a `running`
  row; `unlock <run_id>` (the id is in the lock file and in `history`) marks the run `abandoned`.
- Scheduling is not installed. With Windows Task Scheduler the action would be
  `C:\...\.venv\Scripts\python.exe src/ops_jobs.py run backup --db data\financial_data.db`, start in the repository root;
  exit code 1 = the run was not `succeeded`. A scheduled `pipeline` on production calls VCI and writes production:
  owner decision.

## 4. Replacing production with the refreshed copy (manual)

`ops_migrate.py` builds a candidate from a refreshed copy (Pass 8 `refreshed50.db`) and verifies it against the current
database. Every statement-value difference must be accepted explicitly per ticker / year / table:

```
python src/ops_migrate.py --source <refreshed50.db> --out scratch_work/candidate.db --accept VCB:2025:balance_sheet=new
python src/ops_migrate.py --source <refreshed50.db> --out scratch_work/candidate_old.db --accept VCB:2025:balance_sheet=restore-old
```

`new` keeps the refreshed values; `restore-old` puts the current values back for that group (period metadata kept,
`source` marked as restored, `fetched_at` NULL, ratios recalculated). The third VCB option (exclude VCB FY2025 from
publication) is not a database change.

Rehearsal 2026-11-22 (current = a backup copy of production, source = refreshed50): without `--accept` -> failed,
exactly one problem (18 VCB FY2025 balance-sheet rows); with `new` and with `restore-old` -> verified: non-financial
tables identical, 50/50 tickers ANNUAL, recalculation reproduces every ratio cell, vs current 50 cells become NULL
(FY2022 ROA, strict average) and 2 VCB cells change with `new` (ROE / ROA), none by more than 1 %.

Swap (owner, when decided; nothing else may use the database meanwhile):
1. `python src/ops_jobs.py history` shows no running job; no `logs/ops/job.lock`.
2. `python src/ops_backup.py backup --db data/financial_data.db --label pre_replacement`, then `verify` it.
3. Check that the production SHA-256 still equals `current_sha256_before` in the candidate's `.migration.json`
   (`Get-FileHash data\financial_data.db`); if not, build the candidate again.
4. `Rename-Item data\financial_data.db financial_data_replaced_<date>.db`, then
   `Copy-Item scratch_work\candidate.db data\financial_data.db`; check its SHA-256 = `candidate_sha256`.
5. `python src/ops_health.py` -> `statement_metadata` OK; if a report store exists, `python src/report_store.py mark-stale`.

Rollback: rename the replaced file back (or `ops_backup.py restore` the step-2 backup to a new path and rename it).

## 5. Human Review Ledger

```
python src/review_ledger.py load <HUMAN_REVIEW_PACKET.json>        # 74 items, no verdict
python src/review_ledger.py form review_form.csv                    # the reviewer fills `verdict` and `note`
python src/review_ledger.py import review_form_filled.csv --reviewer "Name"
python src/review_ledger.py status
```

- Verdicts: `OK`, `MINOR` (wording, relevance, repetition), `MAJOR` (misleading, note required), `CRITICAL` (wrong
  value / unit / period, plan shown as done, unsupported claim; note required). Empty = not reviewed.
- Each item has a fingerprint over the reviewed content (claim, classification, area, premises, evidence ids and
  quotes). A changed item has no verdict until it is reviewed again. Verdict rows cannot be updated or deleted; a
  later verdict is a new row and the latest counts. One invalid row -> the whole file is refused; a file can be
  imported once.
- The ledger does not feed the publishing gate (owner decision). Code never writes a verdict.
- Rehearsal 2026-11-22: the Pass 12 packet loads 74 items with 74 distinct fingerprints.

## 6. Claude Code analysis workflow and integrated reports (added 2026-11-23)

No API, no Ollama: Claude Code reads request files and writes answer files; Python validates (`financial_analysis.py`, validator `fa-v3`).

```
python src/financial_analysis.py TICKER... --db data/financial_data.db --export-requests scratch_work/req     # prompt + schema + answer_file
# Claude Code writes scratch_work/<answers>/<answer_file> = {"items": [...]}  (analysis_answers/20261123/ holds the 50-ticker answers and generator)
python src/financial_analysis.py TICKER... --db data/financial_data.db --answers scratch_work/<answers> --out-dir reports/analysis/<run> --packet
python src/integrated_report.py TICKER --db data/financial_data.db --foundation data/foundation/pilot.db --analysis <analysis.json> --out reports/integrated/<run>/TICKER.md
```

Output files are write-once: use a new `--out-dir` / `--out` for every run. A rejected item stays in `ai.rejected` with its reason.
Company profiles: `python src/company_profile.py TICKER... --db data/financial_data.db --allow-production-write` (VCI, after a verified backup; run from
a scratch working directory because importing vnstock writes files into the cwd). Developments packs: `foundation_projects.py validate|load`
(back up `data/foundation/pilot.db` first). Coverage per ticker: `docs/archive/coverage_matrix_20261123.md`.
Checkpoint 2026-11-23: production = refreshed 50 / 50 ANNUAL + 50 profiles; rollback files `data/financial_data_replaced_20261123.db` and
`backups/financial_data_pre_replacement_*.db`, `backups/financial_data_pre_profiles_*.db`.
