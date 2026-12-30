<!-- README.md is generated from docs/README.template.md by src/export_bi.py. Edit the template, not README.md. -->

# B2B Pricing Leakage & Margin Recovery Engine

[![Tests](https://github.com/kaushiksahoo28/b2b-pricing-leakage-engine/actions/workflows/tests.yml/badge.svg)](https://github.com/kaushiksahoo28/b2b-pricing-leakage-engine/actions/workflows/tests.yml)

**In this synthetic dataset, a distributor lost $4.94M of margin outside its own pricing rules. About $3.01M of it is worth winning back.**

Largest source: **Unauthorized discounts**, $2.40M. Just 4 of 16 sales reps account for 56.4% of unauthorized discounts.

**Live demo: [pricing-leakage.vercel.app](https://pricing-leakage.vercel.app/)**

This project takes 56,299 messy invoice rows through cleaning, a MySQL star schema and a recovery model that allows for customers reacting to higher prices. It ends in an interactive web page, a Power BI dashboard and an [executive memo](outputs/EXECUTIVE_MEMO.md).

> **The data is synthetic.** Leakage rates are generator settings, not market evidence. What this project shows is the method: the pipeline has to find leakage that was hidden in the data, and is scored against an answer key it never sees.

**Built with:** Python (pandas, statsmodels, matplotlib), MySQL 8, Power BI, JavaScript and pytest.

## Live demo

![Tour of the live demo: filter by region, follow one leakage type, pick a sales rep, change the recovery assumptions, then check an invoice file](dashboard/web-demo.gif)

*A 34-second tour. The last part uses a small made-up sample file, so its figures differ from the project's results.*

It works on a computer or a phone, with nothing to install.

- **Explore the results.** Filter by region, tier, category, sales rep and period, or click a bar or an account to focus on it.
- **Test the recovery.** See how much is worth winning back if customers react strongly or mildly.
- **Check your own file.** Drop in an invoice CSV to run the same four leakage checks. The file stays in your browser; nothing is uploaded.

**The dashboard:**

![The live demo: margin flowing across the page with four leaks drawn to scale, filters, key figures and charts](dashboard/web.png)

**Checking a file**, here the built-in sample with two deliberate errors:

![The file check: rows used, a repeated line removed, two rows left out with the reason, and the leakage found](dashboard/web-file.png)

**On a phone**, in light and dark mode:

![Three phone screens: the opening picture, the key figures, and leakage by sales rep in dark mode](dashboard/web-phone.png)

## Findings

Across 55,173 invoice lines, 150 accounts and 24 months (January 2024 to December 2025):

- **$4.94M leaked**, equal to 2.1% of contract revenue.
- **$3.01M is worth recovering** once lost volume and lost customers are counted. The range is $2.09M to $3.24M.
- **Leakage is rising**: 1.8% of contract revenue in the 12 months to December 2024, and 2.4% in the 12 months to December 2025. The biggest change is in off-tier price drift, which went from $158K to $806K.
- **4 of 16 sales reps** account for 56.4% of unauthorized discounts.

| Source of leakage | Amount | Share | Accounts affected |
|---|---:|---:|---:|
| Unauthorized discounts | $2.40M | 48.5% | 150 |
| Unbilled freight | $1.05M | 21.3% | 104 |
| Off-tier price drift | $964K | 19.5% | 15 |
| Excess rebates | $526K | 10.6% | 150 |

![Waterfall from contract margin to pocket margin, with the four leakage steps highlighted](outputs/charts/waterfall.png)

## Recommendations

1. **Block unapproved discounts above each rep's limit**, starting with the few reps behind most of them. At stake: $2.40M.
2. **Bill the freight customers agreed to pay.** At stake: $1.05M.
3. **Return drifted accounts to contract price**, in steps of no more than 2.0%. At stake: $964K.
4. **Check rebates against the contract before paying them.** At stake: $526K.

These amounts are leakage before any customer reaction. The chart shows what is left after it.

![Net margin gained as more leakage is recovered, with the pessimistic to optimistic range](outputs/charts/recovery_scenarios.png)

**Read more:** [12 business questions answered in SQL](docs/SQL_ANALYSIS.md) · [executive memo](outputs/EXECUTIVE_MEMO.md) · [KPI, DAX and Tableau specification](docs/KPI_SPEC.md) · [leakage by rep](outputs/charts/leakage_by_rep.png) · [design plan](PLAN.md)

## Power BI version

![Demo of the Power BI dashboard: margin waterfall with leakage in orange, leakage by rep and account, and the recovery page as its scenario and recovery share change](dashboard/demo.gif)

**See it yourself:** download [`PricingLeakage.pbix`](dashboard/PricingLeakage.pbix) and open it in Power BI Desktop. The data is included, so you don't need MySQL.

**Full-size pages:** [overview](dashboard/overview.png) · [who and where](dashboard/who_and_where.png) · [recovery](dashboard/recovery.png)

## How it works

```mermaid
flowchart LR
    A[Generate messy CSVs] --> B[(MySQL staging)]
    B --> C[(Star schema)]
    C --> D[SQL views:<br/>all leakage logic]
    D --> E[Elasticity, churn<br/>and recovery model]
    D --> F[BI tables, charts,<br/>KPI spec, memo, README]
    E --> F
    A -.-> G[Answer key]
    G -.-> H[Reconciliation]
    D -.-> H
```

- **Leakage is defined once.** Only `vw_line_economics` calculates it; every other view adds it up, so totals cannot disagree. Each lost dollar belongs to one leakage type.
- **Detection is scored.** The answer key never enters MySQL. Tests require the views to flag every leaking line the data can reveal, and no others.
- **Bad data stops the load.** Failed checks roll back, and the last good load stays in place.
- **Recovery is not assumed to be free.** Price elasticity comes from a fixed-effects regression. Churn comes from a logistic model with a bootstrap range.
- **No metric is typed by hand.** This README, the live demo, the KPI spec and the memo are filled from `outputs/summary/`. If a language model drafts the memo, any draft containing a typed number is rejected.

| Folder | Contents |
|---|---|
| [`src/`](src/) | Pipeline scripts, and the live demo's source in `src/web/` |
| [`sql/`](sql/) | Schema, cleaning, data quality checks, views and business questions |
| [`dashboard/`](dashboard/) | Power BI report with data (`.pbix`), editable project (`.pbip`), screenshots, measures and colour theme |
| [`tests/`](tests/) | pytest suite |
| [`docs/`](docs/) | Live demo page, input data format, KPI specification, SQL findings and document templates |
| [`outputs/`](outputs/) | Charts, summaries, memo and the live demo's data |
| `data/` | Generated files, not in git |

## How to run

You need **Python 3.11+** and a running **MySQL 8.0.16+** server, with a user that can create databases.

**1. Download and install**

```bash
git clone https://github.com/kaushiksahoo28/b2b-pricing-leakage-engine.git
cd b2b-pricing-leakage-engine
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS or Linux
pip install -r requirements.txt
```

**2. Add your MySQL login.** Copy `.env.example` to `.env` and fill in `MYSQL_USER` and `MYSQL_PASSWORD`. The `pricing_leakage` database is created for you. Its tables are replaced on every load.

**3. Run the pipeline, in this order**

```bash
python src/generate_data.py             # messy CSVs and the answer key
python src/load_mysql.py                # clean, check and load; build the views
python src/reconcile.py                 # compare the views with the answer key
python src/export_bi.py                 # BI tables, charts, KPI spec and this README
python src/build_page.py                # the live demo page, docs/index.html
python src/run_questions.py             # 12 business questions, answered in SQL
python src/generate_memo.py --dry-run   # executive memo from the template, no API key needed
```

The seed is fixed, so a rerun gives the same figures. To see the models on their own, run `python src/elasticity_model.py` or `python src/simulator.py`.

**4. Run the tests**

```bash
pytest -v
```

Tests use a separate database, `pricing_leakage_test`, and delete it afterwards. Tests that need MySQL are skipped if the server cannot be reached. GitHub Actions runs the full suite, with MySQL, on every pull request and every push to `main`.

Node.js is also needed for the tests that run the live demo's own leakage rules against the MySQL results.

**5. Open the live demo on your own run.** Double-click `docs/index.html`, or serve it and open http://localhost:8000:

```bash
python -m http.server 8000 --directory docs
```

**6. Open the Power BI dashboard on your own run** (optional, Windows only). Open `dashboard/PricingLeakage.pbip` in Power BI Desktop. Under Transform data > Edit parameters, set `DataFolder` to the full path of your `data/processed` folder, ending in a backslash. Then click Refresh.

**Use your own data.** Put four CSV files in `data/raw/` and skip the generator. The [input data guide](docs/DATA_FORMAT.md) explains the format and the steps.

**Optional: a memo drafted by a language model.** Set `ANTHROPIC_API_KEY` in `.env` and leave out `--dry-run`. This calls a paid API and sends only the JSON summaries, never invoice rows.

## Data quality

Counts below "Invoice lines loaded" are taken after duplicates are removed.

| Check | Result |
|---|---:|
| Raw rows received | 56,299 |
| Duplicate rows removed | 1,126 |
| Invoice lines loaded | 55,173 |
| Dates converted from other formats | 16,636 |
| Missing discounts recalculated from the net amount | 1,653 |
| Missing freight charges, kept as unknown | 1,687 |
| Return lines, kept as credits | 1,082 |
| Blocking checks passed | 13 of 13 |

## Limitations

- **Synthetic data.** The size and mix of leakage reflect generator settings. Real exports would be messier in ways this data is not.
- **Churn is uncertain.** Only 29 of 150 accounts stopped buying. The evidence is too weak to prove or rule out a link between price increases and lost accounts, so the safe price increase is set from a deliberately cautious reading.
- **The recoverable amount assumes full recovery, all at once.** For 49 of 150 accounts, that would raise the average price by more than the 2.0% limit recommended above. Phasing it in would bring the gain in more slowly, and the model does not estimate how much.
- **Tableau formulas are untested.** The headline Power BI figures were compared with the SQL results by hand. The Tableau versions have not been run.

Four smaller [modelling limits](docs/KPI_SPEC.md#11-modelling-limits) are listed in the KPI specification.

## License

[MIT](LICENSE). You are free to use, change and share this code.
