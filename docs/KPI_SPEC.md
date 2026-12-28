<!-- KPI_SPEC.md is generated from KPI_SPEC.template.md by src/export_bi.py. Edit the template, not the output. -->

# KPI specification

How to rebuild every metric in Power BI Desktop or Tableau Public from the files in `data/processed/`.
The **Expected** values come from the SQL views for the full period (January 2024 to December 2025), with no filters applied. If your report shows something else, check the relationships and filters first.

To add every measure in one go, paste `dashboard/measures.tmdl` into TMDL view in Power BI Desktop.

The finished report is `dashboard/PricingLeakage.pbip`. Its headline figures match the expected values below. The Tableau formulas have not been run yet, so check each one when you use it.

The data is synthetic. Leakage rates are generator settings, not market evidence.

## 1. Model

| File | Grain | Use |
|---|---|---|
| `fact_line_economics.csv` | Invoice line | All leakage and margin measures |
| `dim_customer.csv`, `dim_product.csv`, `dim_rep.csv`, `dim_date.csv` | One row per member | Slicers and groupings |
| `margin_waterfall.csv` | Month × tier × region × step | Waterfall visual only |
| `discount_variance.csv` | Rep × tier | Ready-made discount table; the measures below give the same values |
| `recovery_scenarios.csv` | Scenario × recovery rate × tier × category | Recovery page |
| `guardrails.csv` | Tier × category | Safe price and discount limits |

**Relationships** (all many-to-one, single direction, from `fact_line_economics`):

| Fact column | Dimension column | Active |
|---|---|---|
| `customer_key` | `dim_customer[customer_key]` | Yes |
| `product_key` | `dim_product[product_key]` | Yes |
| `rep_key` | `dim_rep[rep_key]` | Yes |
| `invoice_date_key` | `dim_date[date_key]` | Yes |
| `rebate_date_key` | `dim_date[date_key]` | **No**, used through `USERELATIONSHIP` |

Leave the last four files unrelated to the star. They are already aggregated.

**Loading notes**
- Mark `dim_date` as the date table on `full_date`.
- A blank `freight_billed` in the source means "unknown". Those lines have `freight_known` = 0 and add nothing to unbilled freight.
- `is_return`, `is_breach` and `freight_known` are 0/1 whole numbers.
- Returns are negative lines. Leave them in: they reverse the sale they credit.

## 2. Amounts

Format: currency, no decimals.

| KPI | Definition | DAX | Tableau | Expected |
|---|---|---|---|---|
| `list_revenue` | Quantity × list price | `List Revenue = SUM(fact_line_economics[list_revenue])` | `SUM([list_revenue])` | $265,312,633 |
| `contract_revenue` | Quantity × contract price | `Contract Revenue = SUM(fact_line_economics[contract_revenue])` | `SUM([contract_revenue])` | $236,463,022 |
| `net_invoice_revenue` | Amount invoiced after discounts | `Net Revenue = SUM(fact_line_economics[net_amount])` | `SUM([net_amount])` | $227,162,423 |
| `pocket_revenue` | Net revenue less rebates and unrecovered freight | `Pocket Revenue = SUM(fact_line_economics[pocket_revenue])` | `SUM([pocket_revenue])` | $217,467,764 |
| `pocket_margin` | Pocket revenue less cost of goods | `Pocket Margin = SUM(fact_line_economics[pocket_margin])` | `SUM([pocket_margin])` | $57,930,807 |
| `drift_amt` | Invoiced below the customer's contract price | `Price Drift = SUM(fact_line_economics[drift_amt])` | `SUM([drift_amt])` | $964,090 |
| `unauth_amt` | Discount above the rep's limit, no approval code | `Unauthorized Discount = SUM(fact_line_economics[unauth_amt])` | `SUM([unauth_amt])` | $2,397,180 |
| `excess_rebate_amt` | Rebate paid beyond the contract rate | `Excess Rebate = SUM(fact_line_economics[excess_rebate_amt])` | `SUM([excess_rebate_amt])` | $525,630 |
| `unbilled_freight_amt` | Freight not charged to `PREPAID_ADD` accounts | `Unbilled Freight = SUM(fact_line_economics[unbilled_freight_amt])` | `SUM([unbilled_freight_amt])` | $1,051,885 |
| `total_leakage_amt` | Sum of the four leakage types | `Total Leakage = SUM(fact_line_economics[total_leakage_amt])` | `SUM([total_leakage_amt])` | **$4,938,785** |

SQL source for all of them: `vw_leakage_kpis`, which aggregates `vw_line_economics`.

## 3. Ratios

Format: percentage, two decimals. Always divide sums. Never average a ratio column.
SQL source: `vw_leakage_kpis`.

### `leakage_rate`: total leakage ÷ contract revenue. Expected 2.09%

```dax
Leakage Rate = DIVIDE([Total Leakage], [Contract Revenue])
```
Tableau: `SUM([total_leakage_amt]) / SUM([contract_revenue])`

### `price_realization`: net invoice revenue ÷ list revenue. Expected 85.62%

```dax
Price Realization = DIVIDE([Net Revenue], [List Revenue])
```
Tableau: `SUM([net_amount]) / SUM([list_revenue])`

### `pocket_margin_pct`: pocket margin ÷ pocket revenue. Expected 26.64%

```dax
Pocket Margin % = DIVIDE([Pocket Margin], [Pocket Revenue])
```
Tableau: `SUM([pocket_margin]) / SUM([pocket_revenue])`

### `unauth_discount_rate`: sales lines over the limit ÷ discounted sales lines. Expected 34.00%

```dax
Unauthorized Discount Rate =
DIVIDE(
    CALCULATE(COUNTROWS(fact_line_economics), fact_line_economics[is_return] = 0, fact_line_economics[is_breach] = 1),
    CALCULATE(COUNTROWS(fact_line_economics), fact_line_economics[is_return] = 0, fact_line_economics[discount_pct] > 0)
)
```
Tableau: `SUM(IIF([is_return]=0 AND [is_breach]=1, 1, 0)) / SUM(IIF([is_return]=0 AND [discount_pct]>0, 1, 0))`

### `freight_coverage`: `PREPAID_ADD` lines with known freight billed ÷ all `PREPAID_ADD` lines. Expected 96.93%

```dax
Freight Coverage =
DIVIDE(
    CALCULATE(COUNTROWS(fact_line_economics), dim_customer[freight_terms] = "PREPAID_ADD", fact_line_economics[freight_known] = 1),
    CALCULATE(COUNTROWS(fact_line_economics), dim_customer[freight_terms] = "PREPAID_ADD")
)
```
Tableau: `SUM(IIF([freight_terms]="PREPAID_ADD" AND [freight_known]=1, 1, 0)) / SUM(IIF([freight_terms]="PREPAID_ADD", 1, 0))`

### `top10_account_share`: leakage from the ten largest accounts ÷ total leakage. Expected 25.14%

```dax
Top 10 Account Share =
DIVIDE(
    SUMX(TOPN(10, VALUES(dim_customer[customer_key]), [Total Leakage], DESC), [Total Leakage]),
    [Total Leakage]
)
```
Tableau: create a set `Top 10 Accounts` on `customer_id` (top 10 by `SUM([total_leakage_amt])`), then `SUM(IIF([Top 10 Accounts], [total_leakage_amt], 0)) / SUM([total_leakage_amt])`

### `top3_rep_share`: leakage from the three largest reps ÷ total leakage. Expected 33.90%

```dax
Top 3 Rep Share =
DIVIDE(
    SUMX(TOPN(3, VALUES(dim_rep[rep_key]), [Total Leakage], DESC), [Total Leakage]),
    [Total Leakage]
)
```
Tableau: same pattern, with a set `Top 3 Reps` on `rep_id`

## 4. Discount variance (rep × tier)

SQL source: `vw_discount_variance`. Check against `discount_variance.csv`. Sales lines only.

```dax
Weighted Avg Discount =
DIVIDE(
    SUMX(
        FILTER(fact_line_economics, fact_line_economics[is_return] = 0),
        fact_line_economics[gross_invoiced] * fact_line_economics[discount_pct]
    ),
    CALCULATE(SUM(fact_line_economics[gross_invoiced]), fact_line_economics[is_return] = 0)
)
```
```dax
Discount Std Dev = CALCULATE(STDEV.S(fact_line_economics[discount_pct]), fact_line_economics[is_return] = 0)
```
```dax
Gap to Tier Average = [Weighted Avg Discount] - CALCULATE([Weighted Avg Discount], REMOVEFILTERS(dim_rep))
```

Put `dim_rep[rep_name]` on rows and `dim_customer[tier]` on columns.

Tableau, with `[is_return]=0` as a context filter:
- Average: `SUM([gross_invoiced]*[discount_pct]) / SUM([gross_invoiced])`
- Std dev: `STDEV([discount_pct])`
- Gap: `MIN({FIXED [rep_id],[tier]: SUM([gross_invoiced]*[discount_pct])/SUM([gross_invoiced])}) - MIN({FIXED [tier]: SUM([gross_invoiced]*[discount_pct])/SUM([gross_invoiced])})`

## 5. Rebates by posting date

```dax
Excess Rebate by Posting Date =
CALCULATE([Excess Rebate], USERELATIONSHIP(fact_line_economics[rebate_date_key], dim_date[date_key]))
```
Tableau: add `dim_date.csv` a second time, related on `rebate_date_key`. The full-period total is the same as `excess_rebate_amt`.

## 6. Net recoverable margin

Recovered leakage, less margin lost to lower volume, less margin lost to added churn. **It is not the same as total leakage.** Show both. Source: `src/simulator.py`.

```dax
Net Recoverable (Base, Full) =
CALCULATE(
    SUM(recovery_scenarios[net_recoverable]),
    recovery_scenarios[scenario] = "base",
    recovery_scenarios[recovery_rate] = 1
)
```
Tableau: `SUM(IIF([scenario]="base" AND [recovery_rate]=1, [net_recoverable], 0))`

**Never sum across scenarios or recovery rates.** Each combination is a separate answer to the same question, so set both slicers to single select.

| Expected at full recovery | Gross | Lost volume | Lost to churn | Net |
|---|---:|---:|---:|---:|
| Pessimistic | $4,938,785 | $1,966,968 | $881,112 | $2,090,704 |
| Base | $4,938,785 | $1,831,993 | $93,915 | **$3,012,877** |
| Optimistic | $4,938,785 | $1,695,662 | $0 | $3,243,123 |

For a page with scenario and recovery-rate slicers:

```dax
Gross Recovered = SUM(recovery_scenarios[gross_recovered])
```
```dax
Lost Volume = SUM(recovery_scenarios[volume_loss])
```
```dax
Lost to Churn = SUM(recovery_scenarios[churn_loss])
```
```dax
Net Recoverable = SUM(recovery_scenarios[net_recoverable])
```

## 7. Guardrails

Read `guardrails[max_safe_price_increase_pct]` and `guardrails[max_safe_discount_pct]` directly, with aggregation set to minimum.

- **Price increase:** 2.0%. Added churn stays within 2.0% even on a cautious reading of the churn model.
- **Discount:** the largest discount that keeps average pocket margin at 15.0% or more. The tightest is Platinum Power Tools at 4.5%.

## 8. Context figures

| Field | Meaning | Expected |
|---|---|---:|
| `invoice_lines` | Rows in `fact_line_economics.csv` | 55,173 |
| `accounts` | Accounts with at least one invoice | 150 |
| `months` | Months of data | 24 |
| `first_month`, `last_month` | Period covered | January 2024 to December 2025 |

## 9. Suggested report

1. **Overview:** cards for total leakage, leakage rate, pocket margin % and net recoverable margin; the margin waterfall (section 10); leakage by month.
2. **Who and where:** leakage by rep and by account, the rep × tier discount matrix, and slicers for tier, region and category.
3. **Recovery:** single-select slicers for scenario and recovery rate, gross against net, and the guardrail table.

## 10. Waterfall in Power BI

The visual uses one colour for every falling step, so only leakage should fall. Put the allowed deductions (approved discounts, contract rebates and freight absorbed by terms) in the opening bar. Add two calculated columns to `margin_waterfall`:

```
Chart Step = IF(margin_waterfall[step_no] IN {3, 5, 8, 10, 13}, "Margin with no leakage", margin_waterfall[step_name])
Chart Order = IF(margin_waterfall[step_no] IN {3, 5, 8, 10, 13}, 3, margin_waterfall[step_no])
```

Sort `Chart Step` by `Chart Order`. Put `Chart Step` on Category and the sum of `amount` on Y-axis. Filter `step_no` to 3, 4, 5, 6, 8, 9, 10, 11 and 13. The visual adds the total bar, which should equal pocket margin, $57,930,807. For the allowed deductions step by step, see [the full waterfall](../outputs/charts/waterfall.png).

## 11. Modelling limits

These add to the main limitations in the [README](../README.md#limitations).

- **Customer reaction is simplified.** All recovered leakage, including rebates and freight, is treated as a price increase.
- **Tiers are fixed.** Accounts never change tier, so contract prices are easier to check than in practice.
- **Discounts ignore order size.** They were generated independently of quantity. In real data, large orders often earn larger discounts, which would bias a simple elasticity estimate.
- **Some freight cannot be judged.** 1,201 lines that should carry freight have no billing data. They are left out of leakage.
