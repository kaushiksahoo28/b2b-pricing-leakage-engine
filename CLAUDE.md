\# CLAUDE.md — B2B Pricing Leakage \& Margin Recovery Engine



\## Project Goal

End-to-end commercial analytics pipeline detecting B2B pricing leakage (unauthorized discounts, price-tier drift, rebate erosion, freight absorption) and quantifying recoverable margin.



\## Tech Stack \& Structure

\- Language: Python 3.11+ (`pandas`, `numpy`, `scipy`, `scikit-learn`, `statsmodels`, `sqlalchemy`, `pymysql`, `pytest`)

\- Database: Local MySQL 8+ (star schema + views + data quality checks)

\- BI Layer: Clean aggregated CSV exports ready for Power BI Desktop / Tableau Public

\- GenAI Layer: Python script producing a structured Executive Margin Recovery Memo from verified analytical outputs (never hardcoded numbers)



\## Folder Layout

\- `data/raw/` — generated synthetic raw CSVs (messy on purpose)

\- `data/processed/` — cleaned \& BI-ready tables

\- `sql/` — `01\_schema.sql`, `02\_data\_quality.sql`, `03\_analytical\_views.sql`

\- `src/` — modular Python scripts (`generate\_data.py`, `load\_mysql.py`, `elasticity\_model.py`, `generate\_memo.py`)

\- `tests/` — `pytest` verification suite

\- `outputs/` — charts, summary tables, and executive memo



\## Non-Negotiable Rules

1\. Never hardcode business metrics or summary numbers in docs, scripts, or memos—every number must be computed from the actual dataset.

2\. All Python scripts must be deterministic (`seed=42`) and runnable from the repo root.

3\. Never commit `.env`, database credentials, or `INTERVIEW\_NOTES.md` (add them to `.gitignore`).

4\. Before marking any milestone complete, run the verification command and show the actual terminal output.



\## Verification Commands

\- Run tests: `pytest -v`

\- Verify data pipeline: `python src/generate\_data.py \&\& pytest tests/test\_data.py -v`



