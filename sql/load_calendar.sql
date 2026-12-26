-- Fill dim_date from the loaded data. Run by load_mysql.py after staging, inside its transaction.
-- It covers whole years from the first invoice, up to the end of the month of the last invoice or rebate.
-- Years outside 2000 to 2099 are treated as typing errors: they get no calendar day, so the
-- unparseable_dates check names the rows.

SET SESSION cte_max_recursion_depth = 40000;

-- Read the range first: inside an INSERT, a date such as 30 February would be an error, not a NULL.
SELECT MAKEDATE(YEAR(MIN(invoice_day)), 1),
       LAST_DAY(GREATEST(MAX(invoice_day), COALESCE(MAX(rebate_day), MAX(invoice_day))))
INTO @first_day, @last_day
FROM vw_stg_days
WHERE YEAR(invoice_day) BETWEEN 2000 AND 2099
  AND (rebate_day IS NULL OR YEAR(rebate_day) BETWEEN 2000 AND 2099);

INSERT INTO dim_date
WITH RECURSIVE days AS (
    SELECT CAST(@first_day AS DATE) AS d WHERE @first_day IS NOT NULL
    UNION ALL
    SELECT d + INTERVAL 1 DAY FROM days WHERE d < CAST(@last_day AS DATE)
)
SELECT CAST(DATE_FORMAT(d, '%Y%m%d') AS UNSIGNED), d, YEAR(d), QUARTER(d), MONTH(d),
       MONTHNAME(d), DATE_FORMAT(d, '%Y-%m'), d = LAST_DAY(d)
FROM days;
