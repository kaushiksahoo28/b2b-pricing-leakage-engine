# B2B Pricing Leakage & Margin Recovery Engine: Implementation Plan

**Goal:** Find, size and prioritise recoverable margin in 24 months of B2B invoices, from messy raw data to an executive memo.

**Architecture:** Python generates messy CSVs plus a separate answer key. MySQL stages them as text, cleans them into a star schema and defines every metric once, in views. Python simulates recovery from those views and writes JSON summaries. The memo, README and BI exports read only the views and that JSON.

**Tech Stack:** Python 3.11+, pandas, numpy, statsmodels, matplotlib, pymysql, python-dotenv, anthropic, pytest; MySQL 8.0.16+.

**Spec:** The project brief (5 milestones) and local project rules, which are not in the repo.

**Status:** Approved 2026-12-23. All five milestones complete.

## Global Constraints

- At least 50,000 invoice lines **after** cleaning; 24 months (2024-01-01 to 2025-12-31); 150 accounts; 40 SKUs; 3 tiers.
- Raw defects: ~2% duplicates, nulls in discount and freight, negative quantities for returns, inconsistent date formats.
- Star schema tables: `dim_customer`, `dim_product`, `dim_rep`, `dim_date`, `fact_invoices`.
- The LLM sees only computed JSON summaries, never rows.
- `INTERVIEW_NOTES.md` is gitignored. So are `.env` and `data/`.
- Fixed seed `42`; a rerun reproduces every number.
- No figure in the README or memo is typed by hand.
- The README states that the data is synthetic and that leakage rates are generator settings, not market evidence.

---

## 1. Design decisions

| # | Decision | Default in this plan | Why it matters |
|---|---|---|---|
| D1 | Currency and regions | USD; North, South, East, West | Appears in every output |
| D2 | What counts as unauthorized discount | Only the part **above** the rep's limit, with no approval code | Conservative. Counting the whole discount would inflate the headline |
| D3 | Null freight billed | Stays NULL and never counts as leakage; coverage is reported. On `INCLUDED` accounts the freight cost still counts in pocket margin, because the terms say we paid it | Treating it as 0 on `PREPAID_ADD` would invent leakage |
| D4 | Null discount | Recomputed from net amount, flagged `DERIVED` | It can be recovered exactly, so no guessing |
| D5 | Returns | Kept as credit lines that reverse the original sale | Deleting them would overstate revenue |
| D6 | Where cleaning happens | In MySQL (text staging, then fact) | Shows SQL skill and keeps the raw data auditable |
| D7 | LLM provider | Anthropic API, model set in `.env`; `--dry-run` needs no key | Reviewers can run it for free |

## 2. Table schemas

### Raw files (`data/raw/`)

`customers.csv`, `products.csv` and `reps.csv` are clean and match the dimensions below. `invoices_raw.csv` holds the defects:

`invoice_no, line_no, invoice_date, customer_id, sku, rep_id, quantity, list_price, unit_cost, invoiced_unit_price, discount_pct, approval_code, net_amount, freight_cost, freight_billed, rebate_amount, rebate_posted_date`

The answer key, `data/ground_truth/leakage_labels.csv`, is **never loaded into MySQL**. It only tests whether the SQL finds what was injected.

### Star schema

**dim_customer** (150 rows)

| Column | Type | Notes |
|---|---|---|
| customer_key | INT PK AUTO_INCREMENT | |
| customer_id | VARCHAR(10) UNIQUE | `C001` |
| customer_name, industry | VARCHAR(100), VARCHAR(40) | |
| region | VARCHAR(10) | |
| tier | ENUM('Platinum','Gold','Silver') | 25 / 50 / 75 accounts; fixed for all 24 months |
| contract_discount_pct | DECIMAL(5,4) | 0.18 / 0.10 / 0.04 off list |
| contract_rebate_pct | DECIMAL(5,4) | 0.03 / 0.015 / 0 |
| freight_terms | ENUM('PREPAID_ADD','INCLUDED') | Only `PREPAID_ADD` accounts should be billed freight |
| onboard_date | DATE | |

**dim_product** (40 rows): `product_key` PK, `sku` UNIQUE, `product_name`, `category` (5 categories of 8 SKUs), `current_list_price` DECIMAL(10,2), `current_unit_cost` DECIMAL(10,2)

**dim_rep** (16 rows): `rep_key` PK, `rep_id` UNIQUE, `rep_name`, `region`, `rep_level` ENUM('Rep','Senior','Manager'), `max_discount_pct` DECIMAL(5,4) = 0.05 / 0.08 / 0.12

**dim_date** (2024-01-01 to 2026-03-31, because rebates post up to 90 days late): `date_key` INT PK (yyyymmdd), `full_date`, `year`, `quarter`, `month`, `month_name`, `yr_month` CHAR(7) (`year_month` is a reserved word in MySQL), `is_month_end`

**fact_invoices** (one row per invoice line)

| Column | Type | Notes |
|---|---|---|
| invoice_line_key | BIGINT PK AUTO_INCREMENT | |
| invoice_no, line_no | VARCHAR(20), SMALLINT | UNIQUE together; this is the dedupe key |
| invoice_date_key | INT FK | |
| rebate_date_key | INT FK NULL | Second role of `dim_date` |
| customer_key, product_key, rep_key | INT FK | |
| quantity | INT, CHECK <> 0 | Negative means return |
| is_return | TINYINT | |
| list_price, unit_cost | DECIMAL(10,2) | Values **on the invoice date**; list prices rise once, in Jan 2025 |
| invoiced_unit_price | DECIMAL(10,2) | Before discretionary discount |
| discount_pct | DECIMAL(6,4) NOT NULL | Discretionary, on top of tier pricing |
| discount_source | ENUM('SOURCE','DERIVED') | See D4 |
| approval_code | VARCHAR(20) NULL | |
| net_amount | DECIMAL(14,2) | quantity × invoiced price × (1 − discount) |
| freight_cost | DECIMAL(10,2) | |
| freight_billed | DECIMAL(10,2) **NULL** | NULL means unknown; see D3 |
| rebate_amount | DECIMAL(12,2) DEFAULT 0 | |

Support tables: `stg_invoices` (every column VARCHAR, plus `load_id`) and `dq_results` (`run_at, check_name, stage, severity, failed_rows, status`).

### Views

| View | Grain | Purpose |
|---|---|---|
| `vw_line_economics` | Invoice line | **The only place leakage is calculated.** Every other view reads it |
| `vw_margin_waterfall` | Month × tier × region × step | Invoice-to-pocket waterfall |
| `vw_discount_variance` | Rep × tier | Weighted average, standard deviation, gap to tier average, breach rate |
| `vw_leakage_kpis` | One row | Headline KPIs |
| `vw_leakage_by_account` | Customer | Ranked recovery targets |

## 3. Key metrics

**Waterfall** (each step is signed and must sum exactly to the next subtotal):

```
List revenue                  quantity × list_price
 − Tier discount              contractual, not leakage
= Contract revenue
 − Off-tier price drift       LEAKAGE  quantity × (contract_price − invoiced_unit_price)
 − Authorized discount        within the rep's limit, or approved
 − Unauthorized discount      LEAKAGE  the part above the limit, no approval code
= Net invoice revenue         = net_amount
 − Contract rebate            net_amount × contract_rebate_pct
 − Excess retroactive rebate  LEAKAGE  rebate_amount − contract rebate
 − Freight absorbed by terms  INCLUDED accounts, not leakage
 − Unbilled freight           LEAKAGE  PREPAID_ADD: freight_cost − freight_billed, where known
= Pocket revenue
 − Cost of goods
= Pocket margin
```

`contract_price = ROUND(list_price × (1 − contract_discount_pct), 2)`. Each dollar falls into one leakage type only, so the types add up without double counting.

| KPI | Definition |
|---|---|
| Total leakage | Sum of the four leakage types |
| Leakage rate | Total leakage ÷ contract revenue |
| Price realization | Net invoice revenue ÷ list revenue |
| Pocket margin % | Pocket margin ÷ pocket revenue |
| Unauthorized discount rate | Lines breaching the limit ÷ discounted lines (sales only) |
| Discount variance | Std dev of `discount_pct` by rep and tier, plus gap to the tier's weighted average |
| Leakage concentration | Share of leakage from the top 10 accounts and top 3 reps |
| Freight coverage | Share of `PREPAID_ADD` lines where freight billed is known |
| **Net recoverable margin** | Recovered leakage − margin lost to lower volume − margin lost to added churn |

Total leakage is **not** the same as recoverable margin. The README and memo must show both.

## 4. File list

```
b2b-pricing-leakage-engine/
├── README.md                     rendered from docs/README.template.md
├── PLAN.md  requirements.txt  pytest.ini  .env.example  .gitignore  .gitattributes
├── INTERVIEW_NOTES.md            gitignored
├── src/
│   ├── config.py                 seed, sizes, rates, true elasticities, thresholds
│   ├── generate_data.py          Milestone 1 entry point and summary
│   ├── generate_dimensions.py    customers, products, reps
│   ├── generate_invoices.py      clean sales, leakage, answer key
│   ├── inject_defects.py         duplicates, nulls, date formats
│   ├── db.py                     connection, SQL file runner
│   ├── load_mysql.py             staging, transform, DQ gates
│   ├── reconcile.py              SQL views against the answer key
│   ├── elasticity_model.py       price elasticity by category
│   ├── churn.py                  churn model
│   ├── simulator.py              scenarios and guardrails
│   ├── export_bi.py              CSVs, JSON summaries, charts
│   ├── build_page.py             live demo page (added after Milestone 5)
│   ├── web/                      page template, style, leakage rules (engine.js) and controls (app.js)
│   ├── run_questions.py          answers them in docs/SQL_ANALYSIS.md
│   ├── render.py                 fills {{tokens}} from JSON
│   └── generate_memo.py          LLM memo
├── sql/
│   ├── 01_schema.sql   02_data_quality.sql   03_analytical_views.sql
│   ├── 04_business_questions.sql 12 analyst questions (added after Milestone 5)
│   ├── load_calendar.sql         dim_date from the dates in the data; run by load_mysql.py
│   └── transform_fact.sql        staging to fact; run by load_mysql.py
├── docs/
│   ├── index.html                live demo page, one self-contained file
│   ├── KPI_SPEC.template.md      definitions, DAX, Tableau equivalents
│   ├── KPI_SPEC.md               rendered from the template, with tie-out values
│   ├── MEMO.template.md          memo used by --dry-run
│   └── README.template.md
├── dashboard/                    Power BI project, screenshots, measures and theme
├── tests/                        test_data.py, then one file per later module
├── data/                         gitignored: raw/, ground_truth/, processed/ (BI-ready CSVs)
└── outputs/
    ├── summary/*.json            committed
    ├── web/explorer.json         totals the live demo filters, committed
    ├── charts/*.png              committed
    └── EXECUTIVE_MEMO.md         committed
```

---

## 5. Tasks

**Every task follows the same cycle:** write the listed tests → run them and see them fail → implement → run them and see them pass → commit. Each milestone ends with a stop for your review.

**Review Focus:** likely failures the brief does not mention. Each is pinned to a test in the task shown.

1. MySQL is off or the password is wrong: one clear message, nothing half-loaded (Task 4).
2. The pipeline is run twice: same row counts, no doubled data (Task 4).
3. A date matches no known format: the load stops and names the rows, rather than dropping them (Task 4).
4. Freight is NULL: excluded from leakage, not counted as zero billed (Task 6).
5. The LLM invents a number or the API key is missing: no memo is published with unverified figures (Task 10).

### Milestone 1: Synthetic data

#### Task 1: Project setup and dimensions

**Files:** `requirements.txt`, `pytest.ini`, `.env.example`, `.gitignore`, `src/config.py`, `src/generate_dimensions.py`, `tests/test_data.py`

**Produces:** `CFG` (frozen dataclass); `build_customers(rng)`, `build_products(rng)`, `build_reps(rng)`, each taking `np.random.Generator` and returning `pd.DataFrame`

- [x] Tests:
```python
assert len(customers) == 150 and customers.customer_id.is_unique
assert customers.tier.value_counts().to_dict() == {"Silver": 75, "Gold": 50, "Platinum": 25}
assert len(products) == 40 and (products.groupby("category").size() == 8).all()
assert (products.current_unit_cost < products.current_list_price * 0.82).all()  # profitable at Platinum price
assert len(reps) == 16 and set(reps.region) == set(customers.region)
```
- [x] Implement with the values in section 2. Run `pytest tests/test_data.py -v`; expect all to pass. Commit.

#### Task 2: Sales and leakage

**Files:** `src/generate_invoices.py`, `tests/test_data.py`

**Consumes:** Task 1 dataframes. **Produces:** `build_invoices(customers, products, reps, rng) -> tuple[pd.DataFrame, pd.DataFrame]` returning (invoices in raw column order, labels: `invoice_no, line_no, drift_amt, unauth_amt, excess_rebate_amt, unbilled_freight_amt`)

Settings in `config.py`:

| Setting | Value |
|---|---|
| Volume | 17–21 SKUs per account, each bought in 85% of months |
| True elasticity by category | −0.6, −0.9, −1.2, −1.6, −2.1; quantity responds to net price |
| Discretionary discounts | 35% of lines |
| Unauthorized discounts | ~12% of lines, half of them from 4 of the 16 reps |
| Price drift | 15 Gold/Silver accounts get the next tier's price from a random month on |
| Excess rebates | ~8% of lines, posted 30–90 days after invoice |
| Unbilled freight | ~15% of `PREPAID_ADD` lines |
| Churn | Base 2.5% per quarter, rising with the account's recent price increase |
| Returns | ~2% of sales, copying the original line's price terms with negative quantity |

- [x] Tests:
```python
assert len(sales) >= 50_000
assert sales.invoice_date.dt.to_period("M").nunique() == 24
assert ((inv.quantity * inv.invoiced_unit_price * (1 - inv.discount_pct)).round(2) - inv.net_amount).abs().max() <= 0.01
assert (labels[LEAK_COLS].sum() > 0).all()
assert 0.02 <= labels[LEAK_COLS].sum().sum() / contract_revenue <= 0.05
assert every_return_matches_an_earlier_sale(inv)   # same customer and SKU, |qty| <= sold
assert build_invoices(*dims, rng42()) equals build_invoices(*dims, rng42())  # pd.testing.assert_frame_equal
```
- [x] Implement. Discounts must not depend on order size, or Task 7 would be biased. Run the tests; commit.

#### Task 3: Data defects and raw files

**Files:** `src/inject_defects.py`, `src/generate_data.py`, `tests/test_data.py`

**Produces:** `inject_defects(invoices, rng) -> pd.DataFrame` (all strings); `build_dataset(seed) -> Dataset`; CLI `python src/generate_data.py`

Date formats, told apart by separator so none is ambiguous: `2024-03-05` (70%), `05/03/2024` as DD/MM (15%), `03-05-2024` as MM-DD (10%), `05-Mar-2024` (5%).

- [x] Tests:
```python
assert 0.018 <= raw.duplicated(["invoice_no", "line_no"]).mean() <= 0.022
assert 0.02 <= (raw.discount_pct == "").mean() <= 0.04
assert 0.02 <= (raw.freight_billed == "").mean() <= 0.04
assert (raw.quantity.astype(int) < 0).any()
assert date_format_count(raw.invoice_date) == 4
assert set(zip(raw.invoice_no, raw.line_no)) == set(zip(clean.invoice_no, clean.line_no))  # nothing lost
```
- [x] Implement. About a third of duplicates use a different date format from the original, so `SELECT DISTINCT` cannot remove them. Run `python src/generate_data.py`; expect four files in `data/raw/` and one in `data/ground_truth/`. Commit. **Stop for review.**

### Milestone 2: MySQL

#### Task 4: Schema, staging and load

**Files:** `sql/01_schema.sql`, `sql/transform_fact.sql`, `src/db.py`, `src/load_mysql.py`, `tests/test_sql.py`

**Produces:** `get_connection()`, `run_sql_file(conn, path)`, `load_all(conn, raw_dir) -> dict[str, int]` (row counts); CLI `python src/load_mysql.py`

SQL tests use a separate database, `pricing_leakage_test`, and are skipped with a visible reason if MySQL is unreachable.

- [x] Tests:
```python
assert counts["fact_invoices"] == distinct_business_keys(raw)
assert load_all(conn, raw_dir) == counts                       # second run is identical
assert scalar("SELECT COUNT(*) FROM fact_invoices WHERE discount_source='DERIVED'") == null_discounts_after_dedupe
assert max_abs_diff(fact.discount_pct, answer_key.discount_pct) <= 0.0005
assert fact_dates == clean_dates                               # all four formats parsed correctly
with pytest.raises(DataQualityError, match="unparseable_dates"): load_all(conn, dir_with_bad_date)
with pytest.raises(SystemExit, match="Cannot connect to MySQL"): get_connection(password="wrong")
```
- [x] Implement. `discount_pct` values recomputed from net amount are rounded to 4 decimals, and a breach needs more than 0.0005 above the limit, so rounding cannot create one. Insert in batches (no `LOCAL INFILE`, which is often disabled). Parse dates with `CASE … REGEXP … STR_TO_DATE`; dedupe with `ROW_NUMBER() OVER (PARTITION BY invoice_no, line_no ORDER BY load_id)`; load the fact in one transaction. Run the tests; commit.

#### Task 5: Automated data quality checks

**Files:** `sql/02_data_quality.sql`, `src/load_mysql.py`, `tests/test_sql.py`

**Produces:** `run_dq_checks(conn, stage: str) -> pd.DataFrame`; raises `DataQualityError` if any `ERROR` check fails

| Stage | Checks | Severity |
|---|---|---|
| Staging | duplicates, null discount, null freight, negative quantity, date formats | INFO: counted and reported |
| Staging | unparseable dates, unknown customer/SKU/rep | ERROR: stops the load |
| Fact | duplicate keys, orphan keys, net amount does not recompute (±0.01), invoiced price above contract price, return without an earlier sale, rebate dated before invoice, a month with no sales, under 50,000 rows | ERROR |
| Fact | freight coverage below 95% | WARN |

- [x] Tests: every ERROR check passes on good data; for each of duplicate key, orphan, wrong net amount and unmatched return, calling the check on a staged or temp copy with that fault gives `status == "FAIL"` for that check only.
- [x] Implement; run the tests; commit.

#### Task 6: Analytical views

**Files:** `sql/03_analytical_views.sql`, `tests/test_sql.py`

**Produces:** the five views in section 2. `vw_line_economics` adds `contract_price, list_revenue, contract_revenue, tier_discount_amt, drift_amt, authorized_disc_amt, unauth_amt, contract_rebate_amt, excess_rebate_amt, absorbed_freight_amt, unbilled_freight_amt, total_leakage_amt, pocket_revenue, pocket_margin, freight_known`

- [x] Tests:
```python
assert abs(list_rev - sum_of_deductions - pocket_margin) <= 1.00          # waterfall closes over all rows
for col in LEAK_COLS: assert abs(detected[col] / injected[col] - 1) <= 0.01   # against the answer key, known freight only
assert scalar("SELECT COUNT(*) FROM vw_line_economics WHERE freight_known=0 AND unbilled_freight_amt<>0") == 0
assert waterfall_total == kpi_total == by_account_total                   # same leakage in every view
```
- [x] Implement; run the tests; commit. **Stop for review** with the first real KPI table.

**Built differently from the plan:**
- `src/reconcile.py` is new: it prints detected leakage against the answer key. The tests use the same function.
- Surrogate keys are assigned in a fixed order instead of `AUTO_INCREMENT`, so a rerun gives the same keys.
- One-cent differences on contract price or contract rebate are treated as rounding, not leakage.
- Extra staging checks: `non_numeric_values` (ERROR) and `conflicting_duplicates` (WARN).

### Milestone 3: Elasticity and recovery simulator

#### Task 7: Price elasticity

**Files:** `src/elasticity_model.py`, `tests/test_elasticity_model.py`

**Produces:** `estimate_elasticity(lines: pd.DataFrame) -> pd.DataFrame` with `category, elasticity, ci_low, ci_high, n_obs`

Method: for each category, regress log(quantity) on log(net unit price), with account×SKU and month fixed effects and standard errors clustered by account. Returns are excluded.

- [x] Tests: all five estimates are within ±0.30 of the true values in `config.py`; `ci_low < elasticity < ci_high`; adding return rows to the input does not change the result.
- [x] Implement; run the tests; commit.

#### Task 8: Churn, scenarios and guardrails

**Files:** `src/churn.py`, `src/simulator.py`, `tests/test_churn.py`, `tests/test_simulator.py`

**Produces:**
- `fit_churn(panel) -> ChurnModel`, with `added_churn(price_increase_pct, percentile=50) -> float`
- `simulate(lines, elasticity, churn, recovery_rates) -> pd.DataFrame` with `scenario, tier, category, recovery_rate, gross_recovered, volume_loss, churn_loss, net_recoverable`
- `guardrails(lines, elasticity, churn) -> pd.DataFrame` with `tier, category, max_safe_price_increase_pct, max_safe_discount_pct`

Rules:
- **Churn event:** an account's last purchase is at least 3 months before the data ends. Model: logistic regression by account and quarter on recent price increase and tenure, with bootstrap by account.
- **Few churn events are expected (~30), so the estimate will be uncertain.** The pessimistic recovery scenario uses the 90th bootstrap percentile, the price guardrail the 97.5th, and the README shows the range.
- **Price effect:** all recovered leakage, including rebates and freight, is treated as a price increase to the customer. This is conservative. New volume = old volume × (1 + increase) ^ elasticity.
- **Scenarios:** recover 25%, 50%, 75% or 100% of leakage, each as pessimistic (`ci_low`), base and optimistic (`ci_high`).
- **Safe price increase:** the largest step from 0% to 10% (in 0.5% steps) where pessimistic margin change is ≥ 0 and added churn is ≤ 2 percentage points, reading churn at the **97.5th bootstrap percentile**. This gives **2.0%** for every tier and category. (The first version used the 90th percentile and gave 3.0%; it was tightened at review because the churn evidence is weak.)
- **Safe discount:** the largest discretionary discount that keeps pocket margin at or above 15%.

- [x] Tests:
```python
assert model_on_large_synthetic_panel.added_churn(0.05) > model_on_large_synthetic_panel.added_churn(0.01) >= 0
assert (sim.net_recoverable <= sim.gross_recovered).all()
assert (sim_with_rate_0.net_recoverable == 0).all()
assert simulate_with_zero_elasticity_and_zero_churn.net_recoverable == gross_recovered   # approx, 1e-6
assert pessimistic_total <= base_total <= optimistic_total
assert guard.max_safe_price_increase_pct.between(0, 0.10).all()
```
- [x] Implement; run the tests; commit. **Stop for review** with the guardrail table.

### Milestone 4: BI exports and memo

#### Task 9: Exports and KPI specification

**Files:** `src/export_bi.py`, `docs/KPI_SPEC.md`, `tests/test_export_bi.py`

**Produces:** `data/processed/`: `fact_line_economics.csv`, four dimension CSVs, `margin_waterfall.csv`, `discount_variance.csv`, `recovery_scenarios.csv`, `guardrails.csv`. `outputs/summary/`: `kpis.json`, `leakage.json`, `recovery.json`, `data_quality.json`. `outputs/charts/`: `waterfall.png`, `leakage_by_rep.png`, `recovery_scenarios.png`

`KPI_SPEC.md` gives, for each metric in section 3: definition, SQL source, DAX, Tableau formula, format and the expected value to check against. It also covers relationships (`rebate_date_key` is an inactive relationship, used through `USERELATIONSHIP`) and a suggested three-page report layout.

- [x] Tests: every metric recomputed from `fact_line_economics.csv` matches `kpis.json` within 0.01; CSVs are UTF-8 with ISO dates and an empty string for NULL; every KPI key in the JSON appears in `KPI_SPEC.md`.
- [x] Implement; run the tests; commit.

#### Task 10: Executive memo

**Files:** `src/render.py`, `src/generate_memo.py`, `tests/test_render.py`, `tests/test_generate_memo.py`

**Produces:** `render(template: str, data: dict) -> str`; `generate_memo(summary_dir, dry_run=False) -> Path`; CLI `python src/generate_memo.py [--dry-run]`

**How invented numbers are blocked:** the model receives only the JSON and must write figures as tokens such as `{{kpis.total_leakage}}`. The script rejects any digit outside a token and any unknown token, retries once, then exits without writing. `render` then fills in the real values.

- [x] Tests:
```python
with pytest.raises(KeyError): render("{{kpis.nope}}", data)
assert "{{" not in dry_run_memo
with pytest.raises(MemoValidationError): validate_draft("We lost $4.2M", data)
assert not memo_path.exists()        # after two invalid drafts from a stubbed client
assert prompt_payload_keys == {"kpis", "leakage", "recovery", "data_quality"}
with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"): generate_memo(summary_dir)  # key unset, not dry-run
```
- [x] Implement. Memo is at most one page: headline, where margin leaks, what is recoverable, three actions with owners, risks and assumptions. `--dry-run` fills a fixed template. Run the tests; commit. **Stop for review.**

**Built differently from the plan:**
- `docs/KPI_SPEC.md` is rendered from a template by `export_bi.py`, so its expected values are never typed by hand.
- Number words ("half", "million") are rejected in memo drafts as well as digits, and the synthetic-data note is added by code.
- `fact_line_economics.csv` leaves customer, product and rep attributes to the dimension files.
- Ratios of row counts in the SQL views now keep 6 decimals; MySQL had cut them to 4.

### Milestone 5: README and interview notes

#### Task 11: README and INTERVIEW_NOTES

**Files:** `docs/README.template.md`, `README.md`, `INTERVIEW_NOTES.md`, `tests/test_readme.py`

README order: findings (total leakage, net recoverable margin, top sources) → waterfall chart → recommendations → how it works → how to run → data quality results → limitations. Limitations must cover synthetic data, uncertain churn, fixed tiers, and discounts generated independently of order size.

`INTERVIEW_NOTES.md`: a 60-second pitch, decisions D1–D7 with trade-offs, likely questions with answers, and what would change with real data.

- [x] Tests:
```python
assert README == render(template, summaries)            # README is never edited by hand
assert "synthetic" in README.lower()
assert subprocess.run(["git", "check-ignore", "INTERVIEW_NOTES.md"]).returncode == 0
assert git_ls_files("INTERVIEW_NOTES.md", ".env", "data/") == ""
```
- [x] Implement. From an empty database, run every `src/` stage in the order the README gives, then `pytest -v`; expect no failures and no skipped tests. Commit. **Final review.**
