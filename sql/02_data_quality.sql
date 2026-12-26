-- Data quality checks, as views returning (check_name, severity, failed_rows).
-- load_mysql.py runs them, stores the outcome in dq_results and stops on any failed ERROR check.

-- ---------- Staging: rows that must not be loaded, one line per problem ----------

CREATE OR REPLACE VIEW vw_dq_staging_errors AS
SELECT 'unparseable_dates' AS check_name, s.load_id, s.invoice_no, s.line_no,
       CONCAT(s.invoice_date, ' / ', s.rebate_posted_date) AS bad_value
FROM stg_invoices s
JOIN vw_stg_dates d ON d.load_id = s.load_id
WHERE d.invoice_date_key IS NULL OR (s.rebate_posted_date <> '' AND d.rebate_date_key IS NULL)
UNION ALL
SELECT 'unknown_customer', s.load_id, s.invoice_no, s.line_no, s.customer_id
FROM stg_invoices s LEFT JOIN dim_customer c ON c.customer_id = s.customer_id
WHERE c.customer_key IS NULL
UNION ALL
SELECT 'unknown_sku', s.load_id, s.invoice_no, s.line_no, s.sku
FROM stg_invoices s LEFT JOIN dim_product p ON p.sku = s.sku
WHERE p.product_key IS NULL
UNION ALL
SELECT 'unknown_rep', s.load_id, s.invoice_no, s.line_no, s.rep_id
FROM stg_invoices s LEFT JOIN dim_rep r ON r.rep_id = s.rep_id
WHERE r.rep_key IS NULL
UNION ALL
SELECT 'non_numeric_values', load_id, invoice_no, line_no,
       CONCAT_WS(' | ', line_no, quantity, list_price, unit_cost, invoiced_unit_price, discount_pct,
                 net_amount, freight_cost, freight_billed, rebate_amount)
FROM stg_invoices
WHERE line_no NOT REGEXP '^[0-9]+$'
   OR quantity NOT REGEXP '^-?[0-9]*[1-9][0-9]*$'
   OR list_price NOT REGEXP '^[0-9]+([.][0-9]+)?$'
   OR unit_cost NOT REGEXP '^[0-9]+([.][0-9]+)?$'
   OR invoiced_unit_price NOT REGEXP '^[0-9]*([1-9][0-9]*([.][0-9]+)?|[.][0-9]*[1-9][0-9]*)$'
   OR net_amount NOT REGEXP '^-?[0-9]+([.][0-9]+)?$'
   OR freight_cost NOT REGEXP '^-?[0-9]+([.][0-9]+)?$'
   OR rebate_amount NOT REGEXP '^-?[0-9]+([.][0-9]+)?$'
   OR (discount_pct <> '' AND discount_pct NOT REGEXP '^[0-9]+([.][0-9]+)?$')
   OR (freight_billed <> '' AND freight_billed NOT REGEXP '^-?[0-9]+([.][0-9]+)?$');

CREATE OR REPLACE VIEW vw_dq_staging AS
SELECT 'duplicate_rows' AS check_name, 'INFO' AS severity,
       COUNT(*) - COUNT(DISTINCT invoice_no, line_no) AS failed_rows FROM stg_invoices
UNION ALL
SELECT 'null_discount', 'INFO', COUNT(*) FROM stg_invoices WHERE discount_pct = ''
UNION ALL
SELECT 'null_freight_billed', 'INFO', COUNT(*) FROM stg_invoices WHERE freight_billed = ''
UNION ALL
SELECT 'negative_quantity', 'INFO', COUNT(*) FROM stg_invoices WHERE quantity LIKE '-%'
UNION ALL
SELECT 'non_iso_dates', 'INFO', COUNT(*) FROM stg_invoices
WHERE invoice_date NOT REGEXP '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
UNION ALL
-- Copies that disagree on an amount or a key would make "keep the first copy" a guess.
SELECT 'conflicting_duplicates', 'WARN', COUNT(*)
FROM (SELECT 1 FROM stg_invoices
      GROUP BY invoice_no, line_no
      HAVING COUNT(*) > 1
         AND COUNT(DISTINCT CONCAT_WS('|', customer_id, sku, rep_id, quantity, list_price, unit_cost,
                 invoiced_unit_price, discount_pct, approval_code, net_amount, freight_cost,
                 freight_billed, rebate_amount, rebate_posted_date)) > 1) conflicts
UNION ALL
SELECT c.check_name, 'ERROR', COUNT(e.load_id)
FROM (SELECT 'unparseable_dates' AS check_name UNION ALL SELECT 'unknown_customer' UNION ALL SELECT 'unknown_sku'
      UNION ALL SELECT 'unknown_rep' UNION ALL SELECT 'non_numeric_values') c
LEFT JOIN vw_dq_staging_errors e ON e.check_name = c.check_name
GROUP BY c.check_name;

-- ---------- Fact: is the loaded table internally consistent? ----------

CREATE OR REPLACE VIEW vw_dq_fact AS
SELECT 'duplicate_keys' AS check_name, 'ERROR' AS severity,
       COUNT(*) - COUNT(DISTINCT invoice_no, line_no) AS failed_rows FROM fact_invoices
UNION ALL
SELECT 'orphan_keys', 'ERROR', COUNT(*)
FROM fact_invoices f
LEFT JOIN dim_customer c ON c.customer_key = f.customer_key
LEFT JOIN dim_product  p ON p.product_key = f.product_key
LEFT JOIN dim_rep      r ON r.rep_key = f.rep_key
LEFT JOIN dim_date     d ON d.date_key = f.invoice_date_key
LEFT JOIN dim_date     b ON b.date_key = f.rebate_date_key
WHERE c.customer_key IS NULL OR p.product_key IS NULL OR r.rep_key IS NULL OR d.date_key IS NULL
   OR (f.rebate_date_key IS NOT NULL AND b.date_key IS NULL)
UNION ALL
-- A recomputed discount is rounded to 4 decimals, so it can only reproduce the amount to that precision.
SELECT 'net_amount_mismatch', 'ERROR', COUNT(*)
FROM fact_invoices
WHERE ABS(ROUND(quantity * invoiced_unit_price * (1 - discount_pct), 2) - net_amount)
      > 0.01 + IF(discount_source = 'DERIVED', ABS(quantity * invoiced_unit_price) * 0.00005, 0)
UNION ALL
SELECT 'price_above_contract', 'ERROR', COUNT(*)
FROM fact_invoices f JOIN dim_customer c ON c.customer_key = f.customer_key
WHERE f.invoiced_unit_price > f.list_price * (1 - c.contract_discount_pct) + 0.01
UNION ALL
SELECT 'return_without_sale', 'ERROR', COUNT(*)
FROM fact_invoices r
WHERE r.is_return = 1
  AND NOT EXISTS (SELECT 1 FROM fact_invoices s
                  WHERE s.customer_key = r.customer_key AND s.product_key = r.product_key
                    AND s.invoice_date_key <= r.invoice_date_key
                    AND s.is_return = 0 AND s.quantity >= -r.quantity)
UNION ALL
SELECT 'rebate_before_invoice', 'ERROR', COUNT(*) FROM fact_invoices WHERE rebate_date_key < invoice_date_key
UNION ALL
-- Looks between the first and the last invoice, whatever period the data covers.
SELECT 'month_without_sales', 'ERROR', COUNT(*)
FROM (SELECT d.yr_month
      FROM dim_date d
      JOIN (SELECT MIN(invoice_date_key) AS first_key, MAX(invoice_date_key) AS last_key FROM fact_invoices) span
        ON d.date_key BETWEEN span.first_key AND span.last_key
      LEFT JOIN fact_invoices f ON f.invoice_date_key = d.date_key AND f.is_return = 0
      GROUP BY d.yr_month HAVING COUNT(f.invoice_line_key) = 0) empty_months
UNION ALL
-- A half-exported file loads cleanly but gives wrong totals. The minimum is MIN_INVOICE_LINES in .env.
SELECT 'too_few_rows', 'ERROR',
       GREATEST((SELECT value FROM dq_settings WHERE setting = 'min_invoice_lines') - COUNT(*), 0) FROM fact_invoices
UNION ALL
-- Reports the unknown lines only when they exceed 5% of the lines that should be billed freight.
SELECT 'freight_coverage_below_95pct', 'WARN',
       COALESCE(IF(AVG(f.freight_billed IS NULL) > 0.05, SUM(f.freight_billed IS NULL), 0), 0)
FROM fact_invoices f JOIN dim_customer c ON c.customer_key = f.customer_key
WHERE c.freight_terms = 'PREPAID_ADD';
