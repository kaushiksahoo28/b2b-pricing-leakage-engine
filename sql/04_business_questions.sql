-- Business questions an analyst would be asked about this data, each answered with one query.
-- Run them all and rebuild docs/SQL_ANALYSIS.md with:  python src/run_questions.py
--
-- Leakage is never recalculated here: every query reads the views in 03_analytical_views.sql.
-- "Finding" lines are templates, so no figure is typed by hand: {{r.0.name|pct}} is column "name" in the
-- first result row, {{last.name|pct}} is the last row and {{n|int}} is the number of rows.
-- "Latest" and "previous" periods come from vw_compare_months: 12 months each when the data is long enough.
-- "Format" lines say how to show each column in the document.

-- Q1. Where does each dollar of list price go before it becomes margin?
-- Skills: conditional aggregation, subquery
-- Format: amount=usd, share_of_list=pct
-- Finding: The company keeps {{last.share_of_list|pct}} of list price as pocket margin. The rows marked LEAKAGE are the only ones nobody agreed to.
SELECT step_name,
       step_type,
       ROUND(SUM(amount), 0) AS amount,
       SUM(amount) / (SELECT SUM(amount) FROM vw_margin_waterfall WHERE step_no = 1) AS share_of_list
FROM vw_margin_waterfall
GROUP BY step_no, step_name, step_type
ORDER BY step_no;

-- Q2. Is leakage getting better or worse month by month?
-- Skills: CTE, moving average with a window frame
-- Format: leakage=usd, leakage_rate=pct2, leakage_3m_avg=usd
-- Finding: Leakage was {{r.0.leakage_rate|pct}} of contract revenue in {{r.0.yr_month}} and {{last.leakage_rate|pct}} in {{last.yr_month}}. The rate matters more than the dollar amount, because sales also change from month to month.
WITH monthly AS (
    SELECT yr_month,
           SUM(total_leakage_amt) AS leakage,
           SUM(total_leakage_amt) / SUM(contract_revenue) AS leakage_rate
    FROM vw_line_economics
    GROUP BY yr_month
)
SELECT yr_month,
       ROUND(leakage, 0) AS leakage,
       leakage_rate,
       CASE WHEN ROW_NUMBER() OVER (ORDER BY yr_month) >= 3
            THEN ROUND(AVG(leakage) OVER (ORDER BY yr_month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 0)
       END AS leakage_3m_avg
FROM monthly
ORDER BY yr_month;

-- Q3. Which type of leakage changed most between the last two periods?
-- Skills: UNION ALL to turn columns into rows, conditional aggregation
-- Format: previous_period=usd, latest_period=usd, change_amount=usd, change_pct=pct
-- Finding: {{r.0.leakage_type}} changed most, from {{r.0.previous_period|usdm}} to {{r.0.latest_period|usdm}}. The type that changes fastest is worth a look first, even when it is not the largest.
WITH compared AS (
    SELECT v.*, m.period FROM vw_line_economics v JOIN vw_compare_months m ON m.yr_month = v.yr_month
),
typed AS (
    SELECT period, 'Unauthorized discounts' AS leakage_type, unauth_amt AS amount FROM compared
    UNION ALL
    SELECT period, 'Unbilled freight', unbilled_freight_amt FROM compared
    UNION ALL
    SELECT period, 'Off-tier price drift', drift_amt FROM compared
    UNION ALL
    SELECT period, 'Excess rebates', excess_rebate_amt FROM compared
),
by_year AS (
    SELECT leakage_type,
           SUM(CASE WHEN period = 'previous' THEN amount ELSE 0 END) AS previous_period,
           SUM(CASE WHEN period = 'latest' THEN amount ELSE 0 END) AS latest_period
    FROM typed
    GROUP BY leakage_type
)
SELECT leakage_type,
       ROUND(previous_period, 0) AS previous_period,
       ROUND(latest_period, 0) AS latest_period,
       ROUND(latest_period - previous_period, 0) AS change_amount,
       latest_period / previous_period - 1 AS change_pct
FROM by_year
ORDER BY ABS(latest_period - previous_period) DESC;

-- Q4. How many accounts make up 80% of all leakage?
-- Skills: running total with a window function, Pareto analysis
-- Format: leakage_share=pct, accounts_needed=int, share_of_accounts=pct
-- Finding: It takes {{r.1.accounts_needed|int}} accounts ({{r.1.share_of_accounts|pct}} of them) to reach {{r.1.leakage_share|pct}} of all leakage. The higher that share, the more the fix lies in pricing and billing controls and the less in a short list of accounts.
WITH ranked AS (
    SELECT leakage_rank,
           total_leakage_amt,
           SUM(total_leakage_amt) OVER (ORDER BY leakage_rank) / SUM(total_leakage_amt) OVER () AS cumulative_share
    FROM vw_leakage_by_account
)
SELECT target.share AS leakage_share,
       MIN(ranked.leakage_rank) AS accounts_needed,
       MIN(ranked.leakage_rank) / (SELECT COUNT(*) FROM ranked) AS share_of_accounts
FROM (SELECT 0.50 AS share UNION ALL SELECT 0.80 UNION ALL SELECT 0.90) AS target
JOIN ranked ON ranked.cumulative_share >= target.share
GROUP BY target.share
ORDER BY target.share;

-- Q5. Which accounts moved from low leakage to high leakage in the latest period?
-- Skills: NTILE to form quartiles, chained CTEs
-- Format: previous_rate=pct, latest_rate=pct, change_points=pct
-- Finding: {{n|int}} accounts moved from the lower half to the worst quarter. {{r.0.customer_name}} rose most, from {{r.0.previous_rate|pct}} to {{r.0.latest_rate|pct}}. The last column shows whether price drift is involved.
WITH by_year AS (
    SELECT customer_id, customer_name, tier,
           SUM(CASE WHEN period = 'previous' THEN total_leakage_amt END)
             / SUM(CASE WHEN period = 'previous' THEN contract_revenue END) AS previous_rate,
           SUM(CASE WHEN period = 'latest' THEN total_leakage_amt END)
             / SUM(CASE WHEN period = 'latest' THEN contract_revenue END) AS latest_rate,
           CASE WHEN SUM(drift_amt <> 0) > 0 THEN 'Yes' ELSE 'No' END AS has_price_drift
    FROM vw_line_economics v JOIN vw_compare_months m ON m.yr_month = v.yr_month
    GROUP BY customer_id, customer_name, tier
),
quartiles AS (
    SELECT by_year.*,
           NTILE(4) OVER (ORDER BY previous_rate, customer_id) AS previous_quartile,
           NTILE(4) OVER (ORDER BY latest_rate, customer_id) AS latest_quartile
    FROM by_year
    WHERE previous_rate IS NOT NULL AND latest_rate IS NOT NULL      -- accounts active in both periods
)
SELECT customer_id, customer_name, tier, previous_rate, latest_rate, latest_rate - previous_rate AS change_points, has_price_drift
FROM quartiles
WHERE previous_quartile <= 2 AND latest_quartile = 4
ORDER BY change_points DESC, customer_id;

-- Q6. Which reps discount most compared with colleagues selling to the same tiers, and is it getting worse?
-- Skills: window average over a partition, weighted averages, self-comparison across periods
-- Format: previous_gap=pct2, latest_gap=pct2
-- Finding: {{r.0.rep_name}} is furthest above colleagues who sell to the same tiers, giving away {{r.0.latest_gap|pct2}} more of sales value. Comparing within tiers matters, because some reps simply have more top-tier accounts.
WITH rep_tier AS (
    SELECT period, rep_id, rep_name, tier,
           SUM(gross_invoiced * discount_pct) AS discount_value,
           SUM(gross_invoiced) AS gross_value
    FROM vw_line_economics v JOIN vw_compare_months m ON m.yr_month = v.yr_month
    WHERE is_return = 0
    GROUP BY period, rep_id, rep_name, tier
),
expected AS (
    SELECT rep_tier.*,
           gross_value * SUM(discount_value) OVER (PARTITION BY period, tier)
                       / SUM(gross_value) OVER (PARTITION BY period, tier) AS value_at_tier_average
    FROM rep_tier
),
by_rep AS (
    SELECT rep_id, rep_name,
           SUM(CASE WHEN period = 'previous' THEN discount_value - value_at_tier_average END)
             / SUM(CASE WHEN period = 'previous' THEN gross_value END) AS previous_gap,
           SUM(CASE WHEN period = 'latest' THEN discount_value - value_at_tier_average END)
             / SUM(CASE WHEN period = 'latest' THEN gross_value END) AS latest_gap
    FROM expected
    GROUP BY rep_id, rep_name
)
SELECT rep_id, rep_name, ROUND(previous_gap, 6) AS previous_gap, ROUND(latest_gap, 6) AS latest_gap,
       CASE WHEN latest_gap > previous_gap THEN 'Worse' ELSE 'Better' END AS direction
FROM by_rep
WHERE latest_gap > 0
ORDER BY latest_gap DESC, rep_id;

-- Q7. Who is the biggest source of unauthorized discounts in each region?
-- Skills: RANK with PARTITION BY, top-N per group
-- Format: unauthorized=usd, share_of_region=pct, breach_rate=pct
-- Finding: {{r.0.rep_name}} is the largest source overall and breaks the limit on {{r.0.breach_rate|pct}} of discounted lines. Compare breach rates as well as amounts, because reps who sell more also have more to discount.
WITH by_rep AS (
    SELECT r.region, v.rep_name, v.rep_level,
           SUM(v.unauth_amt) AS unauthorized,
           SUM(v.is_return = 0 AND v.is_breach) / SUM(v.is_return = 0 AND v.discount_pct > 0) AS breach_rate
    FROM vw_line_economics v
    JOIN dim_rep r ON r.rep_key = v.rep_key
    GROUP BY r.region, v.rep_name, v.rep_level
),
ranked AS (
    SELECT by_rep.*,
           RANK() OVER (PARTITION BY region ORDER BY unauthorized DESC) AS region_rank,
           unauthorized / SUM(unauthorized) OVER (PARTITION BY region) AS share_of_region
    FROM by_rep
)
SELECT region, rep_name, rep_level, ROUND(unauthorized, 0) AS unauthorized, share_of_region, breach_rate
FROM ranked
WHERE region_rank = 1
ORDER BY unauthorized DESC;

-- Q8. When did each drifted account slip onto the wrong price, and what has it cost since?
-- Skills: first event per group, TIMESTAMPDIFF
-- Format: months_drifting=int, drift_cost=usd
-- Finding: {{n|int}} accounts were invoiced below their contract price. {{r.0.customer_name}} has cost the most, {{r.0.drift_cost|usdm}} in {{r.0.months_drifting|int}} months. A monthly check of invoiced price against contract price would catch each case early.
SELECT customer_id, customer_name, tier,
       MIN(yr_month) AS first_drift_month,
       TIMESTAMPDIFF(MONTH, STR_TO_DATE(CONCAT(MIN(yr_month), '-01'), '%Y-%m-%d'),
                            STR_TO_DATE(CONCAT(MAX(yr_month), '-01'), '%Y-%m-%d')) + 1 AS months_drifting,
       ROUND(SUM(drift_amt), 0) AS drift_cost
FROM vw_line_economics
WHERE drift_amt <> 0
GROUP BY customer_id, customer_name, tier
ORDER BY drift_cost DESC;

-- Q9. Which products earn the thinnest margin, and does tier matter?
-- Skills: pivot with conditional aggregation
-- Format: platinum_margin=pct, gold_margin=pct, silver_margin=pct, all_tiers=pct
-- Finding: {{r.0.category}} has the thinnest margin overall. It keeps {{r.0.platinum_margin|pct}} on Platinum accounts and {{r.0.silver_margin|pct}} on Silver, which shows how much room each tier leaves for further discounts.
SELECT category,
       SUM(CASE WHEN tier = 'Platinum' THEN pocket_margin END)
         / SUM(CASE WHEN tier = 'Platinum' THEN pocket_revenue END) AS platinum_margin,
       SUM(CASE WHEN tier = 'Gold' THEN pocket_margin END)
         / SUM(CASE WHEN tier = 'Gold' THEN pocket_revenue END) AS gold_margin,
       SUM(CASE WHEN tier = 'Silver' THEN pocket_margin END)
         / SUM(CASE WHEN tier = 'Silver' THEN pocket_revenue END) AS silver_margin,
       SUM(pocket_margin) / SUM(pocket_revenue) AS all_tiers
FROM vw_line_economics
GROUP BY category
ORDER BY all_tiers;

-- Q10. How many invoice lines lose money, and why?
-- Skills: CASE to classify rows, filtering before grouping
-- Format: sales_lines=int, share_of_sales_lines=pct2, margin_lost=usd
-- Finding: The most common case is "{{r.0.reason}}", with {{r.0.sales_lines|int}} sales lines. Losses in the "Profitable without leakage" group are avoidable.
SELECT CASE WHEN pocket_margin + total_leakage_amt >= 0 THEN 'Profitable without leakage'
            ELSE 'Loses money even without leakage' END AS reason,
       COUNT(*) AS sales_lines,
       COUNT(*) / (SELECT COUNT(*) FROM vw_line_economics WHERE is_return = 0) AS share_of_sales_lines,
       ROUND(SUM(pocket_margin), 0) AS margin_lost
FROM vw_line_economics
WHERE is_return = 0 AND pocket_margin < 0
GROUP BY reason
ORDER BY sales_lines DESC;

-- Q11. Which accounts have stopped buying, and how much revenue went with them?
-- Skills: customer recency, HAVING, correlated subquery
-- Format: accounts_lost=int, share_of_tier=pct, monthly_revenue_lost=usd
-- Finding: {{r.0.tier}} accounts for the most lost revenue: {{r.0.share_of_tier|pct}} of its accounts stopped buying. With few accounts per tier, this is a reason to look closer, not proof that one tier is less loyal.
WITH activity AS (
    SELECT v.customer_id, v.customer_name, v.tier,
           MAX(d.full_date) AS last_order,
           SUM(v.net_amount) / COUNT(DISTINCT v.yr_month) AS avg_monthly_revenue
    FROM vw_line_economics v
    JOIN dim_date d ON d.date_key = v.invoice_date_key
    WHERE v.is_return = 0
    GROUP BY v.customer_id, v.customer_name, v.tier
    HAVING MAX(d.full_date) < (SELECT DATE_SUB(MAX(full_date), INTERVAL 3 MONTH) + INTERVAL 1 DAY
                               FROM dim_date WHERE date_key <= (SELECT MAX(invoice_date_key) FROM fact_invoices))
)
SELECT tier,
       COUNT(*) AS accounts_lost,
       COUNT(*) / (SELECT COUNT(*) FROM dim_customer c WHERE c.tier = activity.tier) AS share_of_tier,
       ROUND(SUM(avg_monthly_revenue), 0) AS monthly_revenue_lost
FROM activity
GROUP BY tier
ORDER BY monthly_revenue_lost DESC;

-- Q12. Where is freight going unbilled?
-- Skills: counting rows that meet a condition, handling unknown values
-- Format: billable_lines=int, lines_underbilled=int, underbilled_rate=pct, unbilled_freight=usd
-- Finding: {{r.0.region}} has the most unbilled freight. Compare the rates before acting: if they are similar everywhere, the gap is in the billing process; if one region stands out, start there.
SELECT region,
       SUM(freight_known) AS billable_lines,
       SUM(unbilled_freight_amt > 0) AS lines_underbilled,
       SUM(unbilled_freight_amt > 0) / SUM(freight_known) AS underbilled_rate,
       ROUND(SUM(unbilled_freight_amt), 0) AS unbilled_freight
FROM vw_line_economics
WHERE freight_terms = 'PREPAID_ADD' AND is_return = 0
GROUP BY region
ORDER BY unbilled_freight DESC;
