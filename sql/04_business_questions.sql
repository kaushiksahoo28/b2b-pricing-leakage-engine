-- Business questions an analyst would be asked about this data, each answered with one query.
-- Run them all and rebuild docs/SQL_ANALYSIS.md with:  python src/run_questions.py
--
-- Leakage is never recalculated here: every query reads the views in 03_analytical_views.sql.
-- "Finding" lines are templates, so no figure is typed by hand: {{r.0.name|pct}} is column "name" in the
-- first result row, {{last.name|pct}} is the last row and {{n|int}} is the number of rows.
-- "Format" lines say how to show each column in the document.

-- Q1. Where does each dollar of list price go before it becomes margin?
-- Skills: conditional aggregation, subquery
-- Format: amount=usd, share_of_list=pct
-- Finding: The company keeps {{last.share_of_list|pct}} of list price as pocket margin. Contract terms and approved discounts explain most of the gap between list and pocket revenue. The four leakage steps are small by comparison, but they are the only ones nobody agreed to.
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
-- Finding: Leakage is getting worse. It grew from {{r.0.leakage_rate|pct}} of contract revenue in {{r.0.yr_month}} to {{last.leakage_rate|pct}} in {{last.yr_month}}. The rate matters more than the dollar amount, because sales also change from month to month.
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

-- Q3. Which type of leakage changed most between the two years?
-- Skills: UNION ALL to turn columns into rows, conditional aggregation
-- Format: leakage_2024=usd, leakage_2025=usd, change_amount=usd, change_pct=pct
-- Finding: {{r.0.leakage_type}} is the reason leakage is rising: it went from {{r.0.leakage_2024|usdm}} to {{r.0.leakage_2025|usdm}}, while every other type fell. It is not the largest type, but it is the one to stop first.
WITH typed AS (
    SELECT LEFT(yr_month, 4) AS yr, 'Unauthorized discounts' AS leakage_type, unauth_amt AS amount FROM vw_line_economics
    UNION ALL
    SELECT LEFT(yr_month, 4), 'Unbilled freight', unbilled_freight_amt FROM vw_line_economics
    UNION ALL
    SELECT LEFT(yr_month, 4), 'Off-tier price drift', drift_amt FROM vw_line_economics
    UNION ALL
    SELECT LEFT(yr_month, 4), 'Excess rebates', excess_rebate_amt FROM vw_line_economics
),
by_year AS (
    SELECT leakage_type,
           SUM(CASE WHEN yr = '2024' THEN amount ELSE 0 END) AS leakage_2024,
           SUM(CASE WHEN yr = '2025' THEN amount ELSE 0 END) AS leakage_2025
    FROM typed
    GROUP BY leakage_type
)
SELECT leakage_type,
       ROUND(leakage_2024, 0) AS leakage_2024,
       ROUND(leakage_2025, 0) AS leakage_2025,
       ROUND(leakage_2025 - leakage_2024, 0) AS change_amount,
       leakage_2025 / leakage_2024 - 1 AS change_pct
FROM by_year
ORDER BY ABS(leakage_2025 - leakage_2024) DESC;

-- Q4. How many accounts make up 80% of all leakage?
-- Skills: running total with a window function, Pareto analysis
-- Format: leakage_share=pct, accounts_needed=int, share_of_accounts=pct
-- Finding: Leakage is spread widely. It takes {{r.1.accounts_needed|int}} accounts ({{r.1.share_of_accounts|pct}} of them) to reach {{r.1.leakage_share|pct}} of the total, so fixing a short list of accounts is not enough. The pricing and billing controls need fixing.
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

-- Q5. Which accounts moved from low leakage in 2024 to high leakage in 2025?
-- Skills: NTILE to form quartiles, chained CTEs
-- Format: rate_2024=pct, rate_2025=pct, change_points=pct
-- Finding: {{n|int}} accounts moved from the lower half to the worst quarter. {{r.0.customer_name}} rose most, from {{r.0.rate_2024|pct}} to {{r.0.rate_2025|pct}}. All of them have price drift, which matches the cause found in Q3.
WITH by_year AS (
    SELECT customer_id, customer_name, tier,
           SUM(CASE WHEN yr_month < '2025-01' THEN total_leakage_amt END)
             / SUM(CASE WHEN yr_month < '2025-01' THEN contract_revenue END) AS rate_2024,
           SUM(CASE WHEN yr_month >= '2025-01' THEN total_leakage_amt END)
             / SUM(CASE WHEN yr_month >= '2025-01' THEN contract_revenue END) AS rate_2025,
           CASE WHEN SUM(drift_amt <> 0) > 0 THEN 'Yes' ELSE 'No' END AS has_price_drift
    FROM vw_line_economics
    GROUP BY customer_id, customer_name, tier
),
quartiles AS (
    SELECT by_year.*,
           NTILE(4) OVER (ORDER BY rate_2024, customer_id) AS quartile_2024,
           NTILE(4) OVER (ORDER BY rate_2025, customer_id) AS quartile_2025
    FROM by_year
    WHERE rate_2024 IS NOT NULL AND rate_2025 IS NOT NULL      -- accounts active in both years
)
SELECT customer_id, customer_name, tier, rate_2024, rate_2025, rate_2025 - rate_2024 AS change_points, has_price_drift
FROM quartiles
WHERE quartile_2024 <= 2 AND quartile_2025 = 4
ORDER BY change_points DESC, customer_id;

-- Q6. Which reps discount most compared with colleagues selling to the same tiers, and is it getting worse?
-- Skills: window average over a partition, weighted averages, self-comparison across years
-- Format: gap_2024=pct2, gap_2025=pct2
-- Finding: {{r.0.rep_name}} and {{r.1.rep_name}} give away at least {{r.1.gap_2025|pct2}} more of their sales value than colleagues who sell to the same tiers, and both gaps widened. Comparing within tiers matters, because some reps simply have more top-tier accounts.
WITH rep_tier AS (
    SELECT LEFT(yr_month, 4) AS yr, rep_id, rep_name, tier,
           SUM(gross_invoiced * discount_pct) AS discount_value,
           SUM(gross_invoiced) AS gross_value
    FROM vw_line_economics
    WHERE is_return = 0
    GROUP BY yr, rep_id, rep_name, tier
),
expected AS (
    SELECT rep_tier.*,
           gross_value * SUM(discount_value) OVER (PARTITION BY yr, tier)
                       / SUM(gross_value) OVER (PARTITION BY yr, tier) AS value_at_tier_average
    FROM rep_tier
),
by_rep AS (
    SELECT rep_id, rep_name,
           SUM(CASE WHEN yr = '2024' THEN discount_value - value_at_tier_average END)
             / SUM(CASE WHEN yr = '2024' THEN gross_value END) AS gap_2024,
           SUM(CASE WHEN yr = '2025' THEN discount_value - value_at_tier_average END)
             / SUM(CASE WHEN yr = '2025' THEN gross_value END) AS gap_2025
    FROM expected
    GROUP BY rep_id, rep_name
)
SELECT rep_id, rep_name, ROUND(gap_2024, 6) AS gap_2024, ROUND(gap_2025, 6) AS gap_2025,
       CASE WHEN gap_2025 > gap_2024 THEN 'Worse' ELSE 'Better' END AS direction
FROM by_rep
WHERE gap_2025 > 0
ORDER BY gap_2025 DESC, rep_id;

-- Q7. Who is the biggest source of unauthorized discounts in each region?
-- Skills: RANK with PARTITION BY, top-N per group
-- Format: unauthorized=usd, share_of_region=pct, breach_rate=pct
-- Finding: {{r.0.rep_name}}, {{r.1.rep_name}} and {{r.2.rep_name}} each break their limit on over half of their discounted lines. {{last.region}} has no comparable outlier: its largest source, {{last.rep_name}}, breaks the limit on {{last.breach_rate|pct}}.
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
-- Finding: {{n|int}} accounts slipped onto a price below their contract. {{r.0.customer_name}} has cost the most, {{r.0.drift_cost|usdm}} in {{r.0.months_drifting|int}} months. No account went back to its contract price, so a monthly check of invoiced price against contract price would catch each case early.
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
-- Finding: {{r.0.category}} has the thinnest margin in every tier, and Platinum is the thinnest tier in every category. Platinum {{r.0.category}} keeps only {{r.0.platinum_margin|pct}}, which leaves almost no room for further discounts.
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
-- Finding: Few sales lines lose money, and most of those are avoidable: {{r.0.sales_lines|int}} would have been profitable without leakage. The other {{r.1.sales_lines|int}} were priced too low even within the rules.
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
-- Finding: {{r.0.tier}} lost the largest share of its accounts ({{r.0.share_of_tier|pct}}) and the most revenue. With so few accounts per tier this is a reason to look closer, not proof that {{r.0.tier}} customers are less loyal.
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
-- Finding: Every region underbills about the same share of lines ({{last.underbilled_rate|pct}} to {{r.0.underbilled_rate|pct}}). {{r.0.region}} loses most mainly because it ships more. That points to a gap in the billing process, not to one region.
SELECT region,
       SUM(freight_known) AS billable_lines,
       SUM(unbilled_freight_amt > 0) AS lines_underbilled,
       SUM(unbilled_freight_amt > 0) / SUM(freight_known) AS underbilled_rate,
       ROUND(SUM(unbilled_freight_amt), 0) AS unbilled_freight
FROM vw_line_economics
WHERE freight_terms = 'PREPAID_ADD' AND is_return = 0
GROUP BY region
ORDER BY unbilled_freight DESC;
