# Company Profile — operations runbook

Short, practical guide to the Company Profile layer (business activities, products, business model, revenue
sources) of Viet Equity. Commands are for Windows from the repository root, with the project virtual
environment. Last verified against the code on 2026-11-20 (write guard: Pass 5.1).

> **The production database `data/financial_data.db` is real data.** Never run a command that writes to it
> unless you have a verified backup and you mean it. Tests never use it.

## 1. Architecture

```
Official PDFs (annual reports, audited statements)      VCI company descriptions (vi / en)
        |  evidence/official_fy2025.json (curated quotes,       |  company_profile table
        v  page numbers, SHA-256 of every PDF)                  v
  company_evidence.load_evidence_pack  ---------->  SQLite evidence tables
        (every quote must be found on its PDF page)   company_documents
                                                      company_profile_evidence
                                                      company_business_segments
                                                                |
        profile_extraction.run_profile_extraction  <------------+
          - rules_v2 extraction  (deterministic, from the VCI description)
          - Gemma extraction     (local Ollama, optional)       -> rows "ollama:<model>:vi|en"
          - Gemma synthesis      (business model, cites verified facts) -> rows "ollama:<model>:synthesis"
          - Gemma analysis v3    business_analysis.py: structured facts (figures with unit / currency / period,
                                 temporal status, conflicts) -> 3 domain requests within a token budget -> layered
                                 validator -> accepted rows "business_analysis" + rejected rows
                                 "business_analysis_rejected" (method "ollama:<model>:analysis")
          every output passes validate_claims / validate_synthesis / validate_analysis before it is stored
                                                                |
        company_report.build_company_reports (read-only) <------+
          - re-validates every stored AI statement (report-time validation)
          - writes JSON, schema 1.6 (meta.schema_changes lists what changed since 1.5; earlier lists under "previous")
```

| Term | Meaning |
|---|---|
| Evidence | A curated quote that was found on the cited page of a checksummed official PDF (`verified`). |
| Rule-based extraction | `rules_v2`: fixed patterns over the VCI description. Exact quotes, classification not reviewed (`extracted_unverified`). |
| LLM extraction / synthesis | Gemma output. Only what passes the validator is stored; always `extracted_unverified`, never presented as an audited fact. |
| Report-time validation | The report re-runs the current validator on every stored AI statement. Rejected ones appear only in `ai_synthesis_rejected` with the reason. |
| Fingerprint | SHA-256 of the complete request (prompt, schema, options incl. `num_ctx` / `seed`, model digest, Ollama version). Version `llm-request-v2`. |
| Audit log | One JSON line per model request (request, raw response, output, status). Written only with `--audit-log`. |
| Replay | `ReplayClient` serves outputs from an audit log, only for an exact fingerprint match, without calling Ollama. |

## 2. Commands

Run the test suite (temporary databases only, no network, no Ollama):
```
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -t .
```

Make a scratch copy (every write below goes to such a copy):
```
mkdir scratch_work
copy data\financial_data.db scratch_work\work.db
```

Company Profile reports (read-only; `--db` defaults to the production database but only SELECT queries are
sent — for strictly no file access to production, pass a copy with `--db scratch_work\work.db`):
```
.venv/Scripts/python.exe -B -X utf8 company_report.py VNM HPG FPT SSI TCB --out-dir reports/company_profiles
```

Load / check the evidence pack (writes to `--db`; `--db` is required):
```
.venv/Scripts/python.exe -B -X utf8 company_evidence.py evidence/official_fy2025.json --db scratch_work\work.db
```
Check the printed summary: `rejected` must be empty; documents `OK`, or `NO_TEXT_LAYER` for scanned PDFs.

Refresh the VCI company profiles (network: vnstock / VCI; writes the `company_profile` table of `--db`;
`--db` is required). Run it from a scratch working directory, because `import vnstock` writes `AGENTS.md`
into the current directory:
```
mkdir scratch_cwd
cd scratch_cwd
..\.venv\Scripts\python.exe -B -X utf8 ..\company_profile.py VNM HPG --db ..\scratch_work\work.db
cd ..
```

Rule-based extraction only (writes to `--db`; `--db` is required):
```
.venv/Scripts/python.exe -B -X utf8 profile_extraction.py VNM HPG --db scratch_work\work.db --llm never
```

Gemma extraction + synthesis with an audit log (start `ollama serve` first; about 20-60 s per request):
```
.venv/Scripts/python.exe -B -X utf8 profile_extraction.py VNM HPG FPT SSI TCB --db scratch_work\work.db --llm required --synthesize --audit-log logs/llm_audit/<run_name>.jsonl
```
Use a NEW file name for every run. `logs/` is git-ignored. Without `--audit-log` the run is not replayable.

Gemma business analysis v3 (`business_analysis.py`; facts / inferences with premises / unknowns per area):
```
.venv/Scripts/python.exe -B -X utf8 profile_extraction.py VNM HPG FPT SSI TCB --db scratch_work\work.db --llm required --analyze --audit-log logs/llm_audit/<run_name>.jsonl
```
The CLI also re-runs the rule and LLM extraction for each ticker. To run ONLY the analysis (three or four model
requests per ticker, each preceded by an exact token probe), call it from Python:
```
.venv/Scripts/python.exe -B -X utf8 -c "import business_analysis as ba, profile_extraction as pe; c = pe.OllamaClient(audit_log='logs/llm_audit/<run_name>.jsonl'); assert c.available(); print([ba.analyze('scratch_work/work.db', t, c)['accepted_by_classification'] for t in ['VNM','HPG','FPT','SSI','TCB']])"
```
Budget: num_ctx 8192 (unchanged), output reservation num_predict 2560 per request, input limit 3,829 tokens
(78% of the context minus the reservation). The plan is made with a conservative estimate (3.0 characters per token;
recorded prompts are 3.39-4.07); before each request the exact count is probed; a request over the limit is not
sent, and a response whose prompt_eval_count differs from the probe, or that stopped for length, is discarded. Each
request's numbers are stored with its items and shown in `ai_analysis.generation`.
Accepted items (field `business_analysis`, `EXTRACTED_UNVERIFIED`) and rejected items with their reason (field
`business_analysis_rejected`, `REJECTED_BY_VALIDATOR`) are stored; the report re-validates the accepted ones and
lists them in `business_model.value.ai_analysis` (`facts`, `inferences`, `unknowns`; schema 1.6). An `inference` is
the model's interpretation of its premises, never a company statement. A `fact` is judged only on the text that is
stored for it (statement, assumptions, limitations): premises or reasoning the model attaches to a fact are not kept
and do not count (validator v3.8+), so generation-time and report-time decisions agree. Rows of an earlier v3
prompt (e.g. `analysis-v3.1`) are still re-validated by the v3 validator after the prompt changes (`is_v3_row`), and
`ai_analysis.prompt_version` shows the version that generated the stored rows.
Repeatability: identical requests (same fingerprint) usually return identical outputs on this machine, but not
always (2026-11-21: two SSI runs differed in wording on all three requests). Compare runs by meaning, not bytes.
Evidence metadata for the analysis (temporal status, event period, conflicts, units of table numbers, entities) is
the `fact_metadata` section of the evidence pack; the loader merges an entry only when its figures are in the quote
and its unit / context texts are on the cited page.

**Write guard.** The three write commands (`company_evidence.py`, `company_profile.py`,
`profile_extraction.py`) have no default database: `--db` is required and must be an existing file (a typo
is refused instead of creating a new empty database). The production database is refused unless
`--allow-production-write` is added; it is recognised through relative and absolute paths, hard links,
symbolic links and directory junctions. Use that flag only after a verified backup (section 4). The check
runs before any network request, PDF read, model call or write. `company_report.py` only reads.

Store, check and publish reports (`report_store.py`; reads `--db`, writes only the store folder, never calls a
model). Since 2026-11-21 (Pass 11) there are two kinds of artifact:

| | Internal artifact | Public artifact |
|---|---|---|
| Path | `<store>/reports/<TICKER>/<PERIOD>/v<N>.json` | `<store>/public/<TICKER>/<PERIOD>/v<N>.json` |
| Written | by `build` (every draft) | by `publish` only, after every check passed |
| Content | the full Company Report: AI analysis / synthesis, rejected items, rules_v2 / LLM extractions, prompt / model / audit metadata, data-quality internals | `public_report.project()` of it: an explicit allowlist (see below) |
| Checksum | `json_sha256` in `catalog.db` | `public_json_sha256` in `catalog.db` and in `published/index.json` |
| Use | review, debugging, rebuilding | the only files a website may serve |

Both are written once (temp file + fsync + hard link) and never overwritten. `published/index.json` lists only
current public artifacts (`json_path` = `../public/...`); it never names an internal artifact, a model, a prompt or a
validator version.

Deployment rule (no deploy tool exists yet; whoever builds one must follow this). Withdrawing a report only removes
it from the index: the store keeps every file, so the store folder must NEVER be served or synced as it is. After a
withdrawal these files are still on disk:
- `public/<TICKER>/<PERIOD>/v<N>.json` of every stale, failed or superseded version (e.g. after the VNM restatement
  rehearsal: `public/VNM/FY2025/v1.json` stays next to the current `v2.json`), and public files left by an
  interrupted publish that never reached the catalog;
- every internal artifact in `reports/` (full report incl. AI, rejected items, prompt / model / audit metadata) and
  `catalog.db`.

To publish a site: (1) create a NEW empty output folder; (2) copy `published/index.json` and exactly the files its
`reports[].json_path` entries name, keeping their relative layout; (3) check each copied file's SHA-256 against
`json_sha256` and stop on any mismatch; (4) replace the live output in one atomic step (switch a symlink / rename the
folder / swap the deployment), never by copying over the old output, so a withdrawn file disappears from the site at
the same moment the index stops listing it. Any CDN or browser cache must be purged for withdrawn paths; until then
a withdrawn file can still be served from cache.

What the public projection keeps (everything else, including any unknown field, origin or extraction method, is left
out): financial statement values, stored ratios and calculated metrics with status / reason / unit / definition and
source labels; reporting basis and data-quality findings; VCI profile fields with status `ok`; and official-document
evidence whose `verification_status` is exactly `verified` and `extraction_method` exactly
`curated_from_official_document` (the verified source quote, the name only when it is the exact source text, and the
citation: document, page, URL). Curator summaries and classifications, segment tables and not-disclosed notes are
left out. A second, independent check (`public_report.public_safety_problems` + the unreviewed-content scan) runs on
the projection; any finding blocks validation / publication.

1. Build the draft (internal artifact): `build`. The same inputs return the existing version (`duplicate: true`).
2. Check it: `validate` fails a report whose internal checksum, ticker or schema do not match, whose status is not
   `ok` (e.g. `partial` because periods are unverified), whose stored AI items fail the current validator, whose
   public projection fails the safety check, or whose input data changed.
3. Look at exactly what would be published: `preview` prints the public JSON and the blocking problems; it writes
   nothing. Read it before publishing.
4. Publish: `publish` re-runs every check, writes the public artifact, re-checks every other published report
   against the current data and rewrites the index.
```
.venv/Scripts/python.exe -B -X utf8 report_store.py build VNM --db scratch_work\work.db --store scratch_work\store
.venv/Scripts/python.exe -B -X utf8 report_store.py validate VNM-FY2025-v1 --db scratch_work\work.db --store scratch_work\store
.venv/Scripts/python.exe -B -X utf8 report_store.py preview VNM-FY2025-v1 --db scratch_work\work.db --store scratch_work\store
.venv/Scripts/python.exe -B -X utf8 report_store.py publish VNM-FY2025-v1 --db scratch_work\work.db --store scratch_work\store
.venv/Scripts/python.exe -B -X utf8 report_store.py mark-stale --db scratch_work\work.db --store scratch_work\store
```

Withdrawing stale reports: when a ticker's input rows change (refresh, restatement, recalculation, new evidence),
`mark-stale` marks its validated / published reports `stale` and removes them from `reports` in the index; they are
listed under `stale` with the reason and without a file link. A published report whose public file is missing or
altered becomes `failed` and is removed too. `main.py` runs `mark-stale` at the end of every pipeline run (also after
a crash) when `reports/store/catalog.db` exists. To publish again: `build` a new version, `validate`, `preview`,
`publish`.

When publishing fails:
- `not published: [...]` lists the reasons; the report is `failed` (or `stale` when only the data changed) and the
  index is unchanged. Fix the cause, then `build` a new version (a failed / stale version is never reused).
- An interrupted publish (crash, power cut) may leave a public file without a catalog entry: run `publish` again; an
  identical file is reused. A different file at that path is never overwritten: the report becomes `failed`; build a
  new version.
- If `published/index.json` looks wrong (e.g. after a crash), run `mark-stale`: it always rewrites the index from
  the catalog.
- An interrupted `build` leaves an internal file without a catalog row; the next `build` skips that version number.

Check an audit log (read-only):
```
.venv/Scripts/python.exe -B -X utf8 -c "import profile_extraction as pe; print(pe.ReplayClient('logs/llm_audit/<run_name>.jsonl').integrity_report())"
```
Expected: `verified_v2_records` = number of requests, `rejected_records` = [], `conflicting_fingerprints` = [].

Replay a log into a scratch copy (no Ollama needed):
```
.venv/Scripts/python.exe -B -X utf8 -c "import profile_extraction as pe; c = pe.ReplayClient('logs/llm_audit/<run_name>.jsonl'); print(pe.run_profile_extraction('scratch_work/work.db', ['VNM','HPG','FPT','SSI','TCB'], use_llm='required', synthesize=True, client=c)); print(c.integrity_report()['served'])"
```
Every served entry should have `mode` = `replay_verified_v2`.

Backup before any production operation:
```
copy data\financial_data.db backups\financial_data_pre_<reason>_<YYYYMMDD_HHMMSS>.db
certutil -hashfile data\financial_data.db SHA256
certutil -hashfile backups\financial_data_pre_<reason>_<YYYYMMDD_HHMMSS>.db SHA256
.venv/Scripts/python.exe -c "import sqlite3; print(sqlite3.connect('file:backups/financial_data_pre_<reason>_<YYYYMMDD_HHMMSS>.db?mode=ro', uri=True).execute('PRAGMA integrity_check').fetchone())"
```
The two hashes must be identical and the integrity check must print `('ok',)`. Never delete backups.

## 3. Failure diagnosis

| Symptom | Meaning | What to check |
|---|---|---|
| `RuntimeError: local LLM ollama:gemma4:12b is not available` | Ollama not running, or the model is not installed | `curl http://127.0.0.1:11434/api/version` (server) and `/api/tags` (model list). Do not pull other models. |
| `json.JSONDecodeError`, `KeyError: 'response'`, `TypeError` from a request | The model answered but the response is not usable JSON | The audit log has a record with `"status": "error"` and the error text. Nothing was stored. No automatic retry. |
| `AuditLogError: ... could not be written` | Model answered, audit file not writable (folder missing, disk full, permissions) | The output was withheld on purpose (not stored). Fix the path, re-run. |
| `AuditLogError: refused to write secret-looking keys` | A record contained a key such as `api_key`, `token`, `password` | Nothing was written. Find which response/output produced the key. |
| `LookupError: no logged output for request fingerprint ...` | Replay: the request differs from every logged one | Prompt, schema, options, model digest or Ollama version changed since the log was written. |
| `LookupError: ... failed its integrity check` | Replay: the matching record is altered or was a failed request | `integrity_report()["rejected_records"]` gives the problem per line. |
| `LookupError: ... logged more than once with different outputs` | Replay: conflicting duplicates | Never served; inspect both lines. |
| `ai_synthesis_rejected` in a report | A stored AI statement fails the current validator | Read `rejection_reason`; the statement is not a conclusion of the report. |
| a request with status `not_sent` / `discarded` in `ai_analysis.generation` or the run result | the request did not fit the token budget, was truncated (prompt_eval_count differs from the probe) or stopped for length | Nothing of that request is stored. Reduce the evidence of that area (it is never cut silently) or re-run; do not raise num_ctx without testing memory. |
| `ai_analysis_rejected` in a report, or many `rejected` items in an analysis run | An analysis item fails the current analysis validator (new figure, wrong period / share denominator, generic or competitive claim, wrong company type, ...) | Read the reason per item. Rejected items are never stored as conclusions; do not weaken the validator to make them pass. |
| Pack load `rejected`: `text not found on page N` / document `CHECKSUM_MISMATCH` | Evidence does not match the PDF | Compare the quote with the PDF page; re-download the PDF from the URL in the pack and check its SHA-256. |
| `PRAGMA integrity_check` is not `ok` | SQLite file damaged | Stop. Do not write. Compare with the latest verified backup. |

## 4. Data safety

- `data/financial_data.db` is production data. Inspect it read-only (`sqlite3.connect('file:...?mode=ro', uri=True)`).
- Tests create temporary databases; never point a test or an experiment at the production file.
- Before any production write: verified backup (same SHA-256, `integrity_check` ok), then the write, then
  re-check row counts and hashes of the financial tables (`balance_sheet`, `income_statement`, `cash_flow`,
  `financial_ratios`) — they must not change.
- Audit logs contain the prompts (public company text) and the model outputs; they never contain credentials.
- Never reset, revert, stash or clean Git changes to "fix" something, and never commit backups or logs.
