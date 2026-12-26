"""Milestone 2: load the raw files into MySQL, clean them into the star schema and check the result.

Run from the repo root:  python src/load_mysql.py
"""
import os
from datetime import datetime
from pathlib import Path

import pandas as pd

from config import RAW_DIR
from db import SQL_DIR, get_connection, query, run_sql_file

BATCH = 5_000
DIMENSIONS = {"dim_customer": "customers.csv", "dim_product": "products.csv", "dim_rep": "reps.csv"}
REQUIRED_COLUMNS = {
    "customers.csv": ["customer_id", "customer_name", "industry", "region", "tier", "contract_discount_pct",
                      "contract_rebate_pct", "freight_terms", "onboard_date"],
    "products.csv": ["sku", "product_name", "category", "current_list_price", "current_unit_cost"],
    "reps.csv": ["rep_id", "rep_name", "region", "rep_level", "max_discount_pct"],
    "invoices_raw.csv": ["invoice_no", "line_no", "invoice_date", "customer_id", "sku", "rep_id", "quantity",
                         "list_price", "unit_cost", "invoiced_unit_price", "discount_pct", "approval_code",
                         "net_amount", "freight_cost", "freight_billed", "rebate_amount", "rebate_posted_date"],
}
DEFAULT_MIN_LINES = 1_000
LOADED_TABLES = ["stg_invoices", *DIMENSIONS, "dim_date", "fact_invoices"]


class DataQualityError(Exception):
    """At least one ERROR check failed. The full results are in .results."""

    def __init__(self, message: str, results: pd.DataFrame):
        super().__init__(message)
        self.results = results


def load_all(conn, raw_dir: Path) -> dict[str, int]:
    """Rebuild every table from the raw files and return the row counts.

    Dimensions and fact are replaced in one transaction, so if a check fails
    the last good load stays in place.
    """
    raw = {name: _read(raw_dir / name) for name in REQUIRED_COLUMNS}
    min_lines = _min_invoice_lines()
    # Table and view definitions first: MySQL commits implicitly after each one.
    for name in ("01_schema.sql", "02_data_quality.sql", "03_analytical_views.sql"):
        run_sql_file(conn, SQL_DIR / name)
    _load_staging(conn, raw["invoices_raw.csv"])

    checks = []
    try:
        _load_dimensions(conn, raw)
        with conn.cursor() as cur:
            cur.execute("REPLACE INTO dq_settings VALUES ('min_invoice_lines', %s)", (min_lines,))
        run_sql_file(conn, SQL_DIR / "load_calendar.sql")
        checks.append(run_dq_checks(conn, "staging", record=False))
        run_sql_file(conn, SQL_DIR / "transform_fact.sql")
        checks.append(run_dq_checks(conn, "fact", record=False))
    except DataQualityError as err:
        conn.rollback()
        _record(conn, pd.concat([*checks, err.results]))
        conn.commit()
        raise
    except Exception:
        conn.rollback()
        raise
    _record(conn, pd.concat(checks))
    conn.commit()
    return {table: int(query(conn, f"SELECT COUNT(*) FROM {table}").iloc[0, 0]) for table in LOADED_TABLES}


def run_dq_checks(conn, stage: str, record: bool = True) -> pd.DataFrame:
    """Run the checks for 'staging' or 'fact'. Raises DataQualityError if any ERROR check fails.

    record=True also stores the results in dq_results, which commits the open transaction.
    """
    results = query(conn, f"SELECT check_name, severity, failed_rows FROM vw_dq_{stage}")
    results["failed_rows"] = results.failed_rows.astype(int)
    results.insert(1, "stage", stage)
    results["status"] = [_status(r.severity, r.failed_rows) for r in results.itertuples()]
    if record:
        _record(conn, results)
        conn.commit()
    failed = results[results.status == "FAIL"]
    if len(failed):
        lines = [f"  {r.check_name}: {r.failed_rows:,} row(s){_examples(conn, stage, r.check_name)}"
                 for r in failed.itertuples()]
        raise DataQualityError(f"Data quality checks failed at the {stage} stage:\n" + "\n".join(lines), results)
    return results


def _status(severity: str, failed_rows: int) -> str:
    if severity == "INFO":
        return "INFO"
    if failed_rows == 0:
        return "PASS"
    return "WARN" if severity == "WARN" else "FAIL"


def _examples(conn, stage: str, check_name: str) -> str:
    if stage != "staging":
        return ""
    rows = query(conn, """SELECT invoice_no, line_no, bad_value FROM vw_dq_staging_errors
                          WHERE check_name = %s ORDER BY load_id LIMIT 5""", (check_name,))
    return ", e.g. " + ", ".join(f"{r.invoice_no}/{r.line_no} ({r.bad_value})" for r in rows.itertuples())


def _record(conn, results: pd.DataFrame) -> None:
    now = datetime.now().replace(microsecond=0)
    rows = [(now, r.check_name, r.stage, r.severity, r.failed_rows, r.status) for r in results.itertuples()]
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO dq_results (run_at, check_name, stage, severity, failed_rows, status)
                           VALUES (%s, %s, %s, %s, %s, %s)""", rows)


def _load_staging(conn, invoices: pd.DataFrame) -> None:
    with conn.cursor() as cur:
        cur.execute("TRUNCATE TABLE stg_invoices")
    _insert(conn, "stg_invoices", invoices, key="load_id")
    conn.commit()


def _load_dimensions(conn, raw: dict[str, pd.DataFrame]) -> None:
    with conn.cursor() as cur:
        for table in ("fact_invoices", *DIMENSIONS, "dim_date"):      # fact first: it references the dimensions
            cur.execute(f"DELETE FROM {table}")
    for table, name in DIMENSIONS.items():
        _insert(conn, table, raw[name], key=table.replace("dim_", "") + "_key")


def _read(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise SystemExit(f"Missing {path}. Run: python src/generate_data.py")
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    needed = REQUIRED_COLUMNS[path.name]
    missing = [c for c in needed if c not in df]
    if missing:
        extra = [c for c in df if c not in needed]
        raise SystemExit(f"{path.name} is missing: {', '.join(missing)}."
                         + (f" It has these columns that are not used: {', '.join(extra)}." if extra else "")
                         + " Rename or add the columns, then try again.")
    return df[needed]


def _min_invoice_lines() -> int:
    text = os.getenv("MIN_INVOICE_LINES") or str(DEFAULT_MIN_LINES)
    if not text.isdigit() or int(text) < 1:
        raise SystemExit(f"MIN_INVOICE_LINES in .env must be a whole number of 1 or more, not {text!r}.")
    return int(text)


def _insert(conn, table: str, df: pd.DataFrame, key: str) -> None:
    """Insert in batches, numbering the rows from 1 in file order."""
    cols = [key, *df.columns]
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
    rows = [(i, *row) for i, row in enumerate(df.itertuples(index=False, name=None), 1)]
    with conn.cursor() as cur:
        for start in range(0, len(rows), BATCH):
            cur.executemany(sql, rows[start:start + BATCH])


def main() -> None:
    conn = get_connection()
    try:
        counts = load_all(conn, RAW_DIR)
    except DataQualityError as err:
        raise SystemExit(f"{err}\nNothing was loaded; the previous data is unchanged.") from None
    print("ROWS LOADED")
    for table, n in counts.items():
        print(f"  {table:<18}{n:>10,}")
    print("\nDATA QUALITY CHECKS")
    latest = query(conn, """SELECT stage, check_name, severity, failed_rows, status FROM dq_results
                            WHERE run_at = (SELECT MAX(run_at) FROM dq_results) ORDER BY dq_id""")
    print(latest.to_string(index=False))
    print("\nHEADLINE KPIS (vw_leakage_kpis)")
    for name, value in query(conn, "SELECT * FROM vw_leakage_kpis").iloc[0].items():
        is_ratio = name.endswith(("_rate", "_share", "_pct", "_coverage", "_realization"))
        print(f"  {name:<24}{f'{float(value):.2%}' if is_ratio else f'{float(value):,.0f}':>16}")
    conn.close()


if __name__ == "__main__":
    main()
