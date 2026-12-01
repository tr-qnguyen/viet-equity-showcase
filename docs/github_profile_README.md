<!-- Draft for the GitHub profile page. Create a PUBLIC repository named exactly `tr-qnguyen` on GitHub,
     paste everything below this comment into its README.md, and fill in the [brackets]. -->

# Hi, I'm Tran Quoc Nguyen

Finance student building data tools for Vietnamese equities, interested in FinTech and data quality.

## Featured project: Viet Equity

A stock-research web app for 50 Vietnamese listed companies that **reads the financial statements for you**:
it computes the ratios, explains in plain English what changed, flags the warning signs, and shows which numbers were
checked against the audited annual report.

- **Built-in analyst**: a plain-English report per company (growth, margins, leverage, cash flow, earnings quality);
  every sentence names the figures it uses.
- **Warning signs flagged automatically**: profit not backed by cash, negative free cash flow, Altman Z'' grey / distress
  zone, high leverage, one-off jumps; each with a severity and the rule that fired.
- **Ratios ready to read**: ROE on parent equity, ROA, margins, Altman Z'', Piotroski, bank / broker metrics, compared
  with the industry median.
- **Audit-checked data**: 129 of 200 company-years matched line by line with audited annual reports; two errors in the
  provider's data found and documented (VCB, VHM).
- **Engineering**: Python / SQLite pipeline, read-only FastAPI, React + TypeScript, 1,147 unit tests on temporary
  databases, verified backups and health checks.

**[▶ Live demo](https://tr-qnguyen.github.io/viet-equity-showcase/)** (runs in the browser; 5 of the 50 companies) · Repository: [viet-equity-showcase](https://github.com/tr-qnguyen/viet-equity-showcase) (code, tests, docs; the working repository with data stays private)

## Skills

Python · SQL / SQLite · pandas · FastAPI · React + TypeScript · unittest · Git · financial statement analysis

## Contact

quocnguyentran09@gmail.com
