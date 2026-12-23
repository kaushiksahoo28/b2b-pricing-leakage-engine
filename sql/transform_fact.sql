-- Staging to fact. Run by load_mysql.py inside its transaction, after the staging checks pass.
--   * Duplicates: keep the first copy of each invoice line. DISTINCT would miss the copies
--     that were re-exported in another date format.
--   * Missing discount: recomputed from net amount and flagged DERIVED.
--   * Missing freight billed: stays NULL. Zero would invent leakage.

INSERT INTO fact_invoices
    (invoice_line_key, invoice_no, line_no, invoice_date_key, rebate_date_key, customer_key, product_key,
     rep_key, quantity, is_return, list_price, unit_cost, invoiced_unit_price, discount_pct, discount_source,
     approval_code, net_amount, freight_cost, freight_billed, rebate_amount)
WITH ranked AS (
    SELECT s.*, ROW_NUMBER() OVER (PARTITION BY invoice_no, line_no ORDER BY load_id) AS copy_no
    FROM stg_invoices s
)
SELECT ROW_NUMBER() OVER (ORDER BY d.invoice_date_key, r.invoice_no, CAST(r.line_no AS SIGNED)),
       r.invoice_no,
       r.line_no,
       d.invoice_date_key,
       d.rebate_date_key,
       c.customer_key,
       p.product_key,
       e.rep_key,
       r.quantity,
       r.quantity < 0,
       r.list_price,
       r.unit_cost,
       r.invoiced_unit_price,
       CASE WHEN r.discount_pct = ''
            THEN ROUND(1 - CAST(r.net_amount AS DECIMAL(14,2))
                         / (CAST(r.quantity AS SIGNED) * CAST(r.invoiced_unit_price AS DECIMAL(10,2))), 4)
            ELSE CAST(r.discount_pct AS DECIMAL(6,4)) END,
       IF(r.discount_pct = '', 'DERIVED', 'SOURCE'),
       NULLIF(r.approval_code, ''),
       r.net_amount,
       r.freight_cost,
       NULLIF(r.freight_billed, ''),
       r.rebate_amount
FROM ranked r
JOIN vw_stg_dates d ON d.load_id = r.load_id
JOIN dim_customer c ON c.customer_id = r.customer_id
JOIN dim_product  p ON p.sku = r.sku
JOIN dim_rep      e ON e.rep_id = r.rep_id
WHERE r.copy_no = 1;
