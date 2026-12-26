-- Analytical views. vw_line_economics is the ONLY place leakage is calculated and the only
-- view that reads fact_invoices. Every other view aggregates it, so totals cannot disagree.
--
-- Ratios of row counts are multiplied by 1.000000 first: MySQL keeps only 4 decimals when it
-- divides whole numbers.

-- ---------- Line economics ----------
-- Every dollar between list price and pocket margin falls into exactly one bucket:
--   drift       invoiced below the customer's contract price
--   unauth      discount above the rep's limit, without an approval code (only the part above)
--   excess      rebate paid beyond the contract rate
--   unbilled    freight a PREPAID_ADD customer should have been charged
-- One-cent differences are rounding between systems, not leakage: the invoiced value is taken as correct.
-- Returns carry negative quantities and reverse the leakage of the sale they credit.

CREATE OR REPLACE VIEW vw_line_economics AS
WITH priced AS (
    SELECT f.*,
           d.yr_month, c.customer_id, c.customer_name, c.tier, c.region, c.freight_terms,
           p.sku, p.category, r.rep_id, r.rep_name, r.rep_level, r.max_discount_pct,
           CASE WHEN ABS(ROUND(f.list_price * (1 - c.contract_discount_pct), 2) - f.invoiced_unit_price) <= 0.01
                THEN f.invoiced_unit_price
                ELSE ROUND(f.list_price * (1 - c.contract_discount_pct), 2) END AS contract_price,
           CASE WHEN ABS(ROUND(f.net_amount * c.contract_rebate_pct, 2) - f.rebate_amount) <= 0.01
                THEN f.rebate_amount
                ELSE ROUND(f.net_amount * c.contract_rebate_pct, 2) END AS contract_rebate_amt,
           -- 0.0005 absorbs the rounding of recomputed discounts
           f.approval_code IS NULL AND f.discount_pct > r.max_discount_pct + 0.0005 AS is_breach,
           f.freight_billed IS NOT NULL AS freight_known,
           -- Blank freight_billed: on INCLUDED accounts the terms say we paid, so the cost counts.
           -- On PREPAID_ADD accounts the shortfall is unknown, so it adds nothing.
           CASE WHEN f.freight_billed IS NOT NULL    THEN f.freight_cost - f.freight_billed
                WHEN c.freight_terms = 'INCLUDED'    THEN f.freight_cost
                ELSE 0 END AS unrecovered_freight
    FROM fact_invoices f
    JOIN dim_date     d ON d.date_key = f.invoice_date_key
    JOIN dim_customer c ON c.customer_key = f.customer_key
    JOIN dim_product  p ON p.product_key = f.product_key
    JOIN dim_rep      r ON r.rep_key = f.rep_key
),
split AS (
    SELECT priced.*,
           quantity * list_price AS list_revenue,
           quantity * contract_price AS contract_revenue,
           quantity * invoiced_unit_price AS gross_invoiced,
           quantity * (contract_price - invoiced_unit_price) AS drift_amt,
           IF(is_breach, ROUND(quantity * invoiced_unit_price * (discount_pct - max_discount_pct), 2), 0) AS unauth_amt,
           rebate_amount - contract_rebate_amt AS excess_rebate_amt,
           IF(freight_terms = 'PREPAID_ADD', unrecovered_freight, 0) AS unbilled_freight_amt,
           IF(freight_terms = 'INCLUDED', unrecovered_freight, 0) AS absorbed_freight_amt,
           quantity * unit_cost AS cost_of_goods
    FROM priced
)
SELECT invoice_line_key, invoice_no, line_no, invoice_date_key, rebate_date_key, customer_key, product_key, rep_key,
       yr_month, customer_id, customer_name, tier, region, freight_terms, sku, category,
       rep_id, rep_name, rep_level, max_discount_pct,
       quantity, is_return, list_price, contract_price, invoiced_unit_price, discount_pct, discount_source,
       approval_code, is_breach, freight_known,
       list_revenue,
       list_revenue - contract_revenue AS tier_discount_amt,
       contract_revenue,
       drift_amt,
       gross_invoiced,
       gross_invoiced - net_amount - unauth_amt AS authorized_disc_amt,
       unauth_amt,
       net_amount,
       contract_rebate_amt,
       excess_rebate_amt,
       absorbed_freight_amt,
       unbilled_freight_amt,
       drift_amt + unauth_amt + excess_rebate_amt + unbilled_freight_amt AS total_leakage_amt,
       net_amount - rebate_amount - unrecovered_freight AS pocket_revenue,
       cost_of_goods,
       net_amount - rebate_amount - unrecovered_freight - cost_of_goods AS pocket_margin
FROM split;

-- ---------- Waterfall: month x tier x region x step ----------
-- Deductions are negative, so the steps add up to each subtotal.

CREATE OR REPLACE VIEW vw_margin_waterfall AS
WITH cells AS (
    SELECT yr_month, tier, region,
           SUM(list_revenue) AS list_revenue, SUM(tier_discount_amt) AS tier_discount,
           SUM(contract_revenue) AS contract_revenue, SUM(drift_amt) AS drift,
           SUM(authorized_disc_amt) AS authorized_disc, SUM(unauth_amt) AS unauth,
           SUM(net_amount) AS net_revenue, SUM(contract_rebate_amt) AS contract_rebate,
           SUM(excess_rebate_amt) AS excess_rebate, SUM(absorbed_freight_amt) AS absorbed_freight,
           SUM(unbilled_freight_amt) AS unbilled_freight, SUM(pocket_revenue) AS pocket_revenue,
           SUM(cost_of_goods) AS cost_of_goods, SUM(pocket_margin) AS pocket_margin
    FROM vw_line_economics
    GROUP BY yr_month, tier, region
),
steps AS (
    SELECT 1 AS step_no, 'List revenue' AS step_name, 'SUBTOTAL' AS step_type
    UNION ALL SELECT 2,  'Tier discount',             'CONTRACTUAL'
    UNION ALL SELECT 3,  'Contract revenue',          'SUBTOTAL'
    UNION ALL SELECT 4,  'Off-tier price drift',      'LEAKAGE'
    UNION ALL SELECT 5,  'Authorized discount',       'CONTRACTUAL'
    UNION ALL SELECT 6,  'Unauthorized discount',     'LEAKAGE'
    UNION ALL SELECT 7,  'Net invoice revenue',       'SUBTOTAL'
    UNION ALL SELECT 8,  'Contract rebate',           'CONTRACTUAL'
    UNION ALL SELECT 9,  'Excess rebate',             'LEAKAGE'
    UNION ALL SELECT 10, 'Freight absorbed by terms', 'CONTRACTUAL'
    UNION ALL SELECT 11, 'Unbilled freight',          'LEAKAGE'
    UNION ALL SELECT 12, 'Pocket revenue',            'SUBTOTAL'
    UNION ALL SELECT 13, 'Cost of goods',             'COST'
    UNION ALL SELECT 14, 'Pocket margin',             'SUBTOTAL'
)
SELECT c.yr_month, c.tier, c.region, s.step_no, s.step_name, s.step_type,
       CASE s.step_no
           WHEN 1  THEN c.list_revenue
           WHEN 2  THEN -c.tier_discount
           WHEN 3  THEN c.contract_revenue
           WHEN 4  THEN -c.drift
           WHEN 5  THEN -c.authorized_disc
           WHEN 6  THEN -c.unauth
           WHEN 7  THEN c.net_revenue
           WHEN 8  THEN -c.contract_rebate
           WHEN 9  THEN -c.excess_rebate
           WHEN 10 THEN -c.absorbed_freight
           WHEN 11 THEN -c.unbilled_freight
           WHEN 12 THEN c.pocket_revenue
           WHEN 13 THEN -c.cost_of_goods
           WHEN 14 THEN c.pocket_margin
       END AS amount
FROM cells c CROSS JOIN steps s;

-- ---------- Discount behaviour: rep x tier ----------
-- Rates describe sales lines. unauth_amt is net of returns, so it ties to the KPI total.

CREATE OR REPLACE VIEW vw_discount_variance AS
WITH by_rep AS (
    SELECT rep_key, rep_id, rep_name, rep_level, tier,
           SUM(is_return = 0) AS sales_lines,
           SUM(is_return = 0 AND discount_pct > 0) AS discounted_lines,
           SUM(is_return = 0 AND is_breach) AS breach_lines,
           SUM(IF(is_return = 0, gross_invoiced * discount_pct, 0)) AS discount_value,
           SUM(IF(is_return = 0, gross_invoiced, 0)) AS gross_value,
           STDDEV_SAMP(IF(is_return = 0, discount_pct, NULL)) AS stddev_discount_pct,
           SUM(unauth_amt) AS unauth_amt
    FROM vw_line_economics
    GROUP BY rep_key, rep_id, rep_name, rep_level, tier
)
SELECT rep_key, rep_id, rep_name, rep_level, tier, sales_lines, discounted_lines, breach_lines,
       ROUND(discount_value / NULLIF(gross_value, 0), 6) AS weighted_avg_discount_pct,
       ROUND(stddev_discount_pct, 6) AS stddev_discount_pct,
       ROUND(discount_value / NULLIF(gross_value, 0)
             - SUM(discount_value) OVER (PARTITION BY tier) / SUM(gross_value) OVER (PARTITION BY tier), 6)
           AS gap_to_tier_avg_pct,
       ROUND(breach_lines * 1.000000 / NULLIF(discounted_lines, 0), 6) AS breach_rate,
       unauth_amt
FROM by_rep;

-- ---------- Accounts ranked by leakage ----------

CREATE OR REPLACE VIEW vw_leakage_by_account AS
WITH by_account AS (
    SELECT customer_key, customer_id, customer_name, tier, region,
           SUM(contract_revenue) AS contract_revenue, SUM(net_amount) AS net_invoice_revenue,
           SUM(drift_amt) AS drift_amt, SUM(unauth_amt) AS unauth_amt,
           SUM(excess_rebate_amt) AS excess_rebate_amt, SUM(unbilled_freight_amt) AS unbilled_freight_amt,
           SUM(total_leakage_amt) AS total_leakage_amt, SUM(pocket_margin) AS pocket_margin
    FROM vw_line_economics
    GROUP BY customer_key, customer_id, customer_name, tier, region
)
SELECT ROW_NUMBER() OVER (ORDER BY total_leakage_amt DESC, customer_key) AS leakage_rank,
       by_account.*,
       ROUND(total_leakage_amt / NULLIF(contract_revenue, 0), 6) AS leakage_rate,
       ROUND(total_leakage_amt / SUM(total_leakage_amt) OVER (), 6) AS leakage_share,
       ROUND(SUM(total_leakage_amt) OVER (ORDER BY total_leakage_amt DESC, customer_key)
             / SUM(total_leakage_amt) OVER (), 6) AS cumulative_share
FROM by_account;

-- ---------- Headline KPIs: one row ----------
-- Freight coverage is 1 when no account should be billed for freight: nothing is unknown.

CREATE OR REPLACE VIEW vw_leakage_kpis AS
WITH t AS (
    SELECT COUNT(*) AS invoice_lines,
           SUM(list_revenue) AS list_revenue, SUM(contract_revenue) AS contract_revenue,
           SUM(net_amount) AS net_invoice_revenue, SUM(pocket_revenue) AS pocket_revenue,
           SUM(pocket_margin) AS pocket_margin,
           SUM(drift_amt) AS drift_amt, SUM(unauth_amt) AS unauth_amt,
           SUM(excess_rebate_amt) AS excess_rebate_amt, SUM(unbilled_freight_amt) AS unbilled_freight_amt,
           SUM(total_leakage_amt) AS total_leakage_amt,
           SUM(is_return = 0 AND is_breach) AS breach_lines,
           SUM(is_return = 0 AND discount_pct > 0) AS discounted_lines,
           AVG(IF(freight_terms = 'PREPAID_ADD', freight_known * 1.000000, NULL)) AS freight_coverage
    FROM vw_line_economics
),
top_reps AS (
    SELECT SUM(amt) AS amt
    FROM (SELECT SUM(total_leakage_amt) AS amt FROM vw_line_economics
          GROUP BY rep_key ORDER BY amt DESC LIMIT 3) r
)
SELECT t.invoice_lines, t.list_revenue, t.contract_revenue, t.net_invoice_revenue, t.pocket_revenue, t.pocket_margin,
       t.drift_amt, t.unauth_amt, t.excess_rebate_amt, t.unbilled_freight_amt, t.total_leakage_amt,
       ROUND(t.total_leakage_amt / t.contract_revenue, 6) AS leakage_rate,
       ROUND(t.net_invoice_revenue / t.list_revenue, 6) AS price_realization,
       ROUND(t.pocket_margin / t.pocket_revenue, 6) AS pocket_margin_pct,
       ROUND(t.breach_lines * 1.000000 / t.discounted_lines, 6) AS unauth_discount_rate,
       ROUND(COALESCE(t.freight_coverage, 1), 6) AS freight_coverage,
       (SELECT MAX(cumulative_share) FROM vw_leakage_by_account WHERE leakage_rank <= 10) AS top10_account_share,
       ROUND(top_reps.amt / t.total_leakage_amt, 6) AS top3_rep_share
FROM t CROSS JOIN top_reps;

-- ---------- Months to compare ----------
-- The latest 12 months against the 12 before them. With less than two years of data, the period
-- is split into two equal halves (an odd month at the start is left out).

CREATE OR REPLACE VIEW vw_compare_months AS
WITH months AS (
    SELECT yr_month,
           ROW_NUMBER() OVER (ORDER BY yr_month DESC) AS months_back,
           LEAST(12, FLOOR(COUNT(*) OVER () / 2)) AS period_length
    FROM (SELECT DISTINCT yr_month FROM vw_line_economics) m
)
SELECT yr_month, CASE WHEN months_back <= period_length THEN 'latest' ELSE 'previous' END AS period
FROM months
WHERE months_back <= 2 * period_length;
