<!-- README.md is generated from docs/README.template.md by src/export_bi.py. Edit the template, not README.md. -->

# B2B Pricing Leakage & Margin Recovery Engine

Finds where a B2B distributor loses margin outside its own pricing rules, and estimates how much is worth winning back. It runs from messy invoice exports through a MySQL star schema to a recovery model, BI-ready tables and an executive memo.

> **The data is synthetic.** Leakage rates are generator settings, not market evidence. What this project shows is the method: the pipeline has to find leakage that was hidden in the data, and is scored against an answer key it never sees.

**Built with:** Python (pandas, statsmodels, matplotlib), MySQL 8, pytest. The dashboard is built in Power BI.

![Power BI dashboard: total leakage, leakage rate, pocket margin and recoverable margin, with a margin waterfall and a rising monthly leakage rate](dashboard/overview.png)

**More pages:** [who and where](dashboard/who_and_where.png) · [recovery](dashboard/recovery.png)

## Findings

Across {{kpis.invoice_lines|int}} invoice lines, {{kpis.accounts|int}} accounts and {{kpis.months|int}} months ({{kpis.first_month}} to {{kpis.last_month}}):

- **{{kpis.total_leakage_amt|usdm}} leaked**, equal to {{kpis.leakage_rate|pct}} of contract revenue.
- **{{recovery.scenarios.base.r100.net|usdm}} is worth recovering** once lost volume and lost customers are counted. The range is {{recovery.scenarios.pessimistic.r100.net|usdm}} to {{recovery.scenarios.optimistic.r100.net|usdm}}.
- **Leakage is {{leakage.trend.direction}}**: {{leakage.trend.previous_rate|pct}} of contract revenue in the {{leakage.trend.months|int}} months to {{leakage.trend.previous_end}}, and {{leakage.trend.latest_rate|pct}} in the {{leakage.trend.months|int}} months to {{leakage.trend.latest_end}}. The biggest change is in {{leakage.trend.driver}}, which went from {{leakage.trend.previous_driver_amount|usdm}} to {{leakage.trend.latest_driver_amount|usdm}}.
- **{{leakage.top_unauthorized_reps.count|int}} of {{leakage.top_unauthorized_reps.total_reps|int}} sales reps** account for {{leakage.top_unauthorized_reps.share|pct}} of unauthorized discounts.

| Source of leakage | Amount | Share | Accounts affected |
|---|---:|---:|---:|
| {{leakage.ranked.0.name}} | {{leakage.ranked.0.amount|usdm}} | {{leakage.ranked.0.share|pct}} | {{leakage.ranked.0.accounts|int}} |
| {{leakage.ranked.1.name}} | {{leakage.ranked.1.amount|usdm}} | {{leakage.ranked.1.share|pct}} | {{leakage.ranked.1.accounts|int}} |
| {{leakage.ranked.2.name}} | {{leakage.ranked.2.amount|usdm}} | {{leakage.ranked.2.share|pct}} | {{leakage.ranked.2.accounts|int}} |
| {{leakage.ranked.3.name}} | {{leakage.ranked.3.amount|usdm}} | {{leakage.ranked.3.share|pct}} | {{leakage.ranked.3.accounts|int}} |

![Waterfall from contract margin to pocket margin, with the four leakage steps highlighted](outputs/charts/waterfall.png)

## Recommendations

1. **Block unapproved discounts above each rep's limit**, starting with the few reps behind most of them. At stake: {{leakage.by_type.unauthorized_discount.amount|usdm}}.
2. **Bill the freight customers agreed to pay.** At stake: {{leakage.by_type.unbilled_freight.amount|usdm}}.
3. **Return drifted accounts to contract price**, in steps of no more than {{recovery.guardrail.max_price_increase|pct}}. At stake: {{leakage.by_type.price_drift.amount|usdm}}.
4. **Check rebates against the contract before paying them.** At stake: {{leakage.by_type.excess_rebate.amount|usdm}}.

These amounts are leakage before any customer reaction. The chart shows what is left after it.

![Net margin gained as more leakage is recovered, with the pessimistic to optimistic range](outputs/charts/recovery_scenarios.png)

**Read more:** [12 business questions answered in SQL](docs/SQL_ANALYSIS.md) · [executive memo](outputs/EXECUTIVE_MEMO.md) · [KPI, DAX and Tableau specification](docs/KPI_SPEC.md) · [leakage by rep](outputs/charts/leakage_by_rep.png) · [design plan](PLAN.md)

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
- **No metric is typed by hand.** This README, the KPI spec and the memo are filled from `outputs/summary/`. If a language model drafts the memo, any draft containing a typed number is rejected.

| Folder | Contents |
|---|---|
| [`src/`](src/) | Pipeline scripts |
| [`sql/`](sql/) | Schema, cleaning, data quality checks, views and business questions |
| [`dashboard/`](dashboard/) | Power BI project (three pages), screenshots, measures and colour theme |
| [`tests/`](tests/) | pytest suite |
| [`docs/`](docs/) | Input data format, KPI specification, SQL findings and document templates |
| [`outputs/`](outputs/) | Charts, summaries and memo |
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
python src/run_questions.py             # 12 business questions, answered in SQL
python src/generate_memo.py --dry-run   # executive memo from the template, no API key needed
```

The seed is fixed, so a rerun gives the same figures. To see the models on their own, run `python src/elasticity_model.py` or `python src/simulator.py`.

**4. Run the tests**

```bash
pytest -v
```

Tests use a separate database, `pricing_leakage_test`, and delete it afterwards. Tests that need MySQL are skipped if the server cannot be reached.

**5. Open the dashboard** (optional, Windows only). Open `dashboard/PricingLeakage.pbip` in Power BI Desktop. Under Transform data > Edit parameters, set `DataFolder` to the full path of your `data/processed` folder, ending in a backslash. Then click Refresh.

### Use your own data

Put four CSV files in `data/raw/` with the same names and columns as the generated ones, skip `generate_data.py` and `reconcile.py`, and run the rest. **[Input data format](docs/DATA_FORMAT.md)** explains every column with an example.

- **Any period works.** The calendar and the year-on-year comparison follow the dates in the data.
- **Minimum size** is `MIN_INVOICE_LINES` in `.env`. It guards against half-exported files.
- **Tiers** must be Platinum, Gold or Silver, and rep levels Rep, Senior or Manager. Discounts, rebates and limits come from your files.
- **The recovery estimate needs enough history** to see accounts leave. If there are too few, `export_bi.py` says so and stops. The SQL results still work.
- **Dashboard captions** were written for the sample data. The figures refresh, but check the titles.

**Optional: a memo drafted by a language model.** Set `ANTHROPIC_API_KEY` in `.env` and leave out `--dry-run`. This calls a paid API and sends only the JSON summaries, never invoice rows.

## Data quality

Counts below "Invoice lines loaded" are taken after duplicates are removed.

| Check | Result |
|---|---:|
| Raw rows received | {{data_quality.raw_rows|int}} |
| Duplicate rows removed | {{data_quality.duplicate_rows_removed|int}} |
| Invoice lines loaded | {{data_quality.loaded_lines|int}} |
| Dates converted from other formats | {{data_quality.dates_converted|int}} |
| Missing discounts recalculated from the net amount | {{data_quality.discounts_recalculated|int}} |
| Missing freight charges, kept as unknown | {{data_quality.freight_unknown|int}} |
| Return lines, kept as credits | {{data_quality.returns_loaded|int}} |
| Blocking checks passed | {{data_quality.blocking_checks_passed|int}} of {{data_quality.blocking_checks|int}} |

## Limitations

- **Synthetic data.** The size and mix of leakage reflect generator settings. Real exports would be messier in ways this data is not.
- **Churn is uncertain.** Only {{recovery.churn.accounts_lost|int}} of {{recovery.churn.accounts|int}} accounts stopped buying. The evidence is {{recovery.churn.evidence}}, so the safe price increase is set from a deliberately cautious reading.
- **The recoverable amount assumes full recovery, all at once.** For {{recovery.guardrail.accounts_above_limit_at_full_recovery|int}} of {{recovery.churn.accounts|int}} accounts, that would raise the average price by more than the {{recovery.guardrail.max_price_increase|pct}} limit recommended above. Phasing it in would bring the gain in more slowly, and the model does not estimate how much.
- **Customer reaction is simplified.** All recovered leakage, including rebates and freight, is treated as a price increase.
- **Tiers are fixed.** Accounts never change tier, so contract prices are easier to check than in practice.
- **Discounts ignore order size.** They were generated independently of quantity. In real data, large orders often earn larger discounts, which would bias a simple elasticity estimate.
- **Some freight cannot be judged.** {{data_quality.unknown_freight_lines|int}} lines that should carry freight have no billing data. They are left out of leakage.
- **Tableau formulas are untested.** The headline Power BI figures were compared with the SQL results by hand. The Tableau versions have not been run.

## License

[MIT](LICENSE). You are free to use, change and share this code.
