-- Star schema, staging table and calendar. Safe to rerun: nothing is dropped.
-- Reloading is done by load_mysql.py inside one transaction.

-- ---------- Staging: the raw export, untouched, every value as text ----------

CREATE TABLE IF NOT EXISTS stg_invoices (
    load_id             INT          NOT NULL PRIMARY KEY COMMENT 'Row position in the source file',
    invoice_no          VARCHAR(50)  NOT NULL,
    line_no             VARCHAR(50)  NOT NULL,
    invoice_date        VARCHAR(50)  NOT NULL,
    customer_id         VARCHAR(50)  NOT NULL,
    sku                 VARCHAR(50)  NOT NULL,
    rep_id              VARCHAR(50)  NOT NULL,
    quantity            VARCHAR(50)  NOT NULL,
    list_price          VARCHAR(50)  NOT NULL,
    unit_cost           VARCHAR(50)  NOT NULL,
    invoiced_unit_price VARCHAR(50)  NOT NULL,
    discount_pct        VARCHAR(50)  NOT NULL,
    approval_code       VARCHAR(50)  NOT NULL,
    net_amount          VARCHAR(50)  NOT NULL,
    freight_cost        VARCHAR(50)  NOT NULL,
    freight_billed      VARCHAR(50)  NOT NULL,
    rebate_amount       VARCHAR(50)  NOT NULL,
    rebate_posted_date  VARCHAR(50)  NOT NULL,
    KEY ix_stg_business_key (invoice_no, line_no)
);

CREATE TABLE IF NOT EXISTS dq_results (
    dq_id       BIGINT       NOT NULL AUTO_INCREMENT PRIMARY KEY,
    run_at      DATETIME     NOT NULL,
    check_name  VARCHAR(60)  NOT NULL,
    stage       VARCHAR(10)  NOT NULL,
    severity    ENUM('INFO','WARN','ERROR') NOT NULL,
    failed_rows INT          NOT NULL,
    status      ENUM('INFO','PASS','WARN','FAIL') NOT NULL
);

-- ---------- Dimensions ----------
-- Surrogate keys are assigned by the load in a fixed order, so a rerun gives the same keys.

CREATE TABLE IF NOT EXISTS dim_customer (
    customer_key          INT          NOT NULL PRIMARY KEY,
    customer_id           VARCHAR(10)  NOT NULL UNIQUE,
    customer_name         VARCHAR(100) NOT NULL,
    industry              VARCHAR(40)  NOT NULL,
    region                VARCHAR(10)  NOT NULL,
    tier                  ENUM('Platinum','Gold','Silver') NOT NULL,
    contract_discount_pct DECIMAL(5,4) NOT NULL,
    contract_rebate_pct   DECIMAL(5,4) NOT NULL,
    freight_terms         ENUM('PREPAID_ADD','INCLUDED') NOT NULL,
    onboard_date          DATE         NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_product (
    product_key        INT           NOT NULL PRIMARY KEY,
    sku                VARCHAR(20)   NOT NULL UNIQUE,
    product_name       VARCHAR(100)  NOT NULL,
    category           VARCHAR(40)   NOT NULL,
    current_list_price DECIMAL(10,2) NOT NULL,
    current_unit_cost  DECIMAL(10,2) NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_rep (
    rep_key          INT          NOT NULL PRIMARY KEY,
    rep_id           VARCHAR(10)  NOT NULL UNIQUE,
    rep_name         VARCHAR(100) NOT NULL,
    region           VARCHAR(10)  NOT NULL,
    rep_level        ENUM('Rep','Senior','Manager') NOT NULL,
    max_discount_pct DECIMAL(5,4) NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_date (
    date_key     INT         NOT NULL PRIMARY KEY COMMENT 'yyyymmdd',
    full_date    DATE        NOT NULL UNIQUE,
    `year`       SMALLINT    NOT NULL,
    `quarter`    TINYINT     NOT NULL,
    `month`      TINYINT     NOT NULL,
    month_name   VARCHAR(10) NOT NULL,
    yr_month     CHAR(7)     NOT NULL,
    is_month_end TINYINT     NOT NULL
);

-- Runs to March 2026 because rebates post up to 90 days after the last invoice.
INSERT IGNORE INTO dim_date
WITH RECURSIVE days AS (
    SELECT DATE '2024-01-01' AS d
    UNION ALL
    SELECT d + INTERVAL 1 DAY FROM days WHERE d < DATE '2026-03-31'
)
SELECT CAST(DATE_FORMAT(d, '%Y%m%d') AS UNSIGNED), d, YEAR(d), QUARTER(d), MONTH(d),
       MONTHNAME(d), DATE_FORMAT(d, '%Y-%m'), d = LAST_DAY(d)
FROM days;

-- ---------- Fact: one row per invoice line ----------

CREATE TABLE IF NOT EXISTS fact_invoices (
    invoice_line_key    BIGINT        NOT NULL PRIMARY KEY,
    invoice_no          VARCHAR(20)   NOT NULL,
    line_no             SMALLINT      NOT NULL,
    invoice_date_key    INT           NOT NULL,
    rebate_date_key     INT           NULL COMMENT 'Second role of dim_date',
    customer_key        INT           NOT NULL,
    product_key         INT           NOT NULL,
    rep_key             INT           NOT NULL,
    quantity            INT           NOT NULL COMMENT 'Negative means return',
    is_return           TINYINT       NOT NULL,
    list_price          DECIMAL(10,2) NOT NULL COMMENT 'On the invoice date',
    unit_cost           DECIMAL(10,2) NOT NULL COMMENT 'On the invoice date',
    invoiced_unit_price DECIMAL(10,2) NOT NULL COMMENT 'Before the discretionary discount',
    discount_pct        DECIMAL(6,4)  NOT NULL COMMENT 'Discretionary, on top of tier pricing',
    discount_source     ENUM('SOURCE','DERIVED') NOT NULL,
    approval_code       VARCHAR(20)   NULL,
    net_amount          DECIMAL(14,2) NOT NULL,
    freight_cost        DECIMAL(10,2) NOT NULL,
    freight_billed      DECIMAL(10,2) NULL COMMENT 'NULL means unknown, not zero',
    rebate_amount       DECIMAL(12,2) NOT NULL DEFAULT 0,
    UNIQUE KEY uq_invoice_line (invoice_no, line_no),
    KEY ix_customer_product (customer_key, product_key, invoice_date_key),
    CONSTRAINT fk_fact_invoice_date FOREIGN KEY (invoice_date_key) REFERENCES dim_date (date_key),
    CONSTRAINT fk_fact_rebate_date  FOREIGN KEY (rebate_date_key)  REFERENCES dim_date (date_key),
    CONSTRAINT fk_fact_customer     FOREIGN KEY (customer_key)     REFERENCES dim_customer (customer_key),
    CONSTRAINT fk_fact_product      FOREIGN KEY (product_key)      REFERENCES dim_product (product_key),
    CONSTRAINT fk_fact_rep          FOREIGN KEY (rep_key)          REFERENCES dim_rep (rep_key),
    CONSTRAINT ck_quantity_not_zero CHECK (quantity <> 0)
);

-- ---------- Date parsing: the only place it happens ----------
-- Each source format has its own separator and field widths, so none is ambiguous.
-- A date that fits no format, or is not a real calendar day, gets a NULL key.

CREATE OR REPLACE VIEW vw_stg_dates AS
SELECT p.load_id, i.date_key AS invoice_date_key, r.date_key AS rebate_date_key
FROM (
    SELECT load_id,
           CASE
               WHEN invoice_date REGEXP '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'    THEN STR_TO_DATE(invoice_date, '%Y-%m-%d')
               WHEN invoice_date REGEXP '^[0-9]{2}/[0-9]{2}/[0-9]{4}$'    THEN STR_TO_DATE(invoice_date, '%d/%m/%Y')
               WHEN invoice_date REGEXP '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'    THEN STR_TO_DATE(invoice_date, '%m-%d-%Y')
               WHEN invoice_date REGEXP '^[0-9]{2}-[A-Za-z]{3}-[0-9]{4}$' THEN STR_TO_DATE(invoice_date, '%d-%b-%Y')
           END AS invoice_day,
           CASE
               WHEN rebate_posted_date REGEXP '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                   THEN STR_TO_DATE(rebate_posted_date, '%Y-%m-%d')
           END AS rebate_day
    FROM stg_invoices
) p
LEFT JOIN dim_date i ON i.full_date = p.invoice_day
LEFT JOIN dim_date r ON r.full_date = p.rebate_day;
