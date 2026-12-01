<!-- Draft for the GitHub profile page. Create a PUBLIC repository named exactly `tr-qnguyen` on GitHub,
     paste everything below this comment into its README.md, and fill in the [brackets]. -->

# Hi, I'm Tran Quoc Nguyen

Finance student building data tools for Vietnamese equities, interested in FinTech and data quality.

## Featured project: Viet Equity

A research web app for 50 Vietnamese listed companies: financial statements and ratios, a screener, side-by-side
comparison, company developments from official reports and a valuation calculator with Excel export. Every number shows
whether it was checked against the audited annual report.

- **Data pipeline** (Python, SQLite): annual statements with period and scope checks; a year that cannot be proven
  annual is flagged, never guessed.
- **Audit reconciliation**: stored values checked line by line against audited annual reports (PDF page + checksum);
  129 of 200 company-years verified, and two provider errors found and documented (VCB, VHM).
- **Metrics and screening**: ROE on parent equity, ROA, margins, Altman Z'', Piotroski, bank / broker metrics gated by
  accounting identities; every value has a status and a reason.
- **AI with guard rails**: Claude-written commentary must pass a fail-closed validator (every number copied from a cited
  fact, no advice wording) and a human review before anyone sees it.
- **Company developments with sources**: projects, contracts and capacity changes taken from official reports,
  each quote checked on the cited PDF page.
- **Web app**: read-only FastAPI + React / TypeScript; valuation calculator (FCFF / residual income) with Excel export.
- **Engineering**: 1,000+ unit tests on temporary databases, verified backups, health checks, migrations built as a new
  file and swapped manually.

Repository: [viet-equity-showcase](https://github.com/tr-qnguyen/viet-equity-showcase) (code, tests, docs; the working repository with data stays private)

## Skills

Python · SQL / SQLite · pandas · FastAPI · React + TypeScript · unittest · Git · financial statement analysis

## Contact

quocnguyentran09@gmail.com
