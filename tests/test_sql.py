"""Milestone 2 checks: load, data quality gates and views, run against a throwaway MySQL database."""
import re

import pandas as pd
import pytest

from config import LEAK_COLS, ROOT
from db import get_connection, query
from load_mysql import DataQualityError, load_all, run_dq_checks
from reconcile import reconcile, view_totals

KEY = ["invoice_no", "line_no"]


@pytest.fixture(scope="session")
def fact(conn, counts):
    return query(conn, """SELECT f.*, d.full_date FROM fact_invoices f
                          JOIN dim_date d ON d.date_key = f.invoice_date_key""")


@pytest.fixture(scope="module")
def reloaded(conn, dirs, counts):
    """Good data again in staging, after the bad-file tests above have replaced it."""
    return load_all(conn, dirs[0])


def scalar(conn, sql):
    return query(conn, sql).iloc[0, 0]


def copy_raw(source, target, **overrides):
    """Copy the raw files, replacing single cells of the first invoice row.

    500 invoice rows are enough: these loads must stop at the staging checks, before the fact table.
    """
    target.mkdir(exist_ok=True)
    for path in source.glob("*.csv"):
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        if path.name == "invoices_raw.csv":
            df = df.head(500).copy()
            for col, value in overrides.items():
                df.loc[0, col] = value
        df.to_csv(target / path.name, index=False)
    return target


# ---------- Load ----------

def test_wrong_password_gives_one_clear_message(conn):
    with pytest.raises(SystemExit, match="Cannot connect to MySQL"):
        get_connection(password="definitely-wrong")


def test_fact_has_one_row_per_business_key(counts, data):
    assert counts["fact_invoices"] == len(data.raw.drop_duplicates(KEY))
    assert counts["stg_invoices"] == len(data.raw)
    assert (counts["dim_customer"], counts["dim_product"], counts["dim_rep"]) == (150, 40, 16)


def test_second_load_gives_identical_rows(conn, dirs, counts):
    checksum = "CHECKSUM TABLE fact_invoices, dim_customer, dim_product, dim_rep, dim_date"
    before = query(conn, checksum)
    assert load_all(conn, dirs[0]) == counts
    pd.testing.assert_frame_equal(query(conn, checksum), before)


def test_all_date_formats_parse_to_the_true_date(fact, data):
    merged = fact.merge(data.invoices, on=KEY, suffixes=("", "_true"), validate="1:1")
    assert len(merged) == len(data.invoices)
    assert (pd.to_datetime(merged.full_date) == merged.invoice_date).all()


def test_null_discounts_are_recomputed_from_net_amount(fact, data):
    first = data.raw.drop_duplicates(KEY)
    assert (fact.discount_source == "DERIVED").sum() == (first.discount_pct == "").sum() > 0
    merged = fact.merge(data.invoices, on=KEY, suffixes=("", "_true"), validate="1:1")
    assert (merged.discount_pct.astype(float) - merged.discount_pct_true).abs().max() <= 0.0005


def test_null_freight_stays_null(fact, data):
    first = data.raw.drop_duplicates(KEY)
    assert fact.freight_billed.isna().sum() == (first.freight_billed == "").sum() > 0


@pytest.mark.parametrize("check, overrides", [
    ("unparseable_dates", {"invoice_date": "2024.03.05"}),
    ("unparseable_dates", {"invoice_date": "2024-02-30"}),
    ("unknown_customer", {"customer_id": "C999"}),
    ("unknown_sku", {"sku": "XXX-99"}),
    ("unknown_rep", {"rep_id": "R99"}),
    ("non_numeric_values", {"net_amount": "n/a"}),
])
def test_bad_source_row_stops_the_load_and_keeps_the_last_good_data(conn, dirs, counts, tmp_path, check, overrides):
    before = query(conn, "CHECKSUM TABLE fact_invoices")
    with pytest.raises(DataQualityError, match=check) as err:
        load_all(conn, copy_raw(dirs[0], tmp_path / "bad", **overrides))
    if check == "unparseable_dates":
        assert "INV-000001/1" in str(err.value)          # names the row
    pd.testing.assert_frame_equal(query(conn, "CHECKSUM TABLE fact_invoices"), before)
    last = query(conn, "SELECT status FROM dq_results WHERE check_name = %s ORDER BY dq_id DESC LIMIT 1", (check,))
    assert last.status[0] == "FAIL"                       # the failure is on record


@pytest.mark.parametrize("missing", ["invoices_raw.csv", "reps.csv"])
def test_missing_file_changes_nothing(conn, reloaded, dirs, tmp_path, missing):
    checksum = "CHECKSUM TABLE stg_invoices, fact_invoices, dim_customer, dim_rep"
    before = query(conn, checksum)
    partial = copy_raw(dirs[0], tmp_path / "partial")
    (partial / missing).unlink()
    with pytest.raises(SystemExit, match=missing):
        load_all(conn, partial)
    pd.testing.assert_frame_equal(query(conn, checksum), before)


# ---------- Data quality checks ----------

def test_good_data_passes_every_error_check(conn, reloaded):
    for stage in ("staging", "fact"):
        result = run_dq_checks(conn, stage)
        errors = result[result.severity == "ERROR"]
        assert len(errors) > 0 and (errors.status == "PASS").all()


def test_info_checks_count_the_injected_defects(conn, reloaded, data):
    found = run_dq_checks(conn, "staging").set_index("check_name").failed_rows
    raw = data.raw
    assert found["duplicate_rows"] == raw.duplicated(KEY).sum()
    assert found["null_discount"] == (raw.discount_pct == "").sum()
    assert found["null_freight_billed"] == (raw.freight_billed == "").sum()
    assert found["negative_quantity"] == (raw.quantity.astype(int) < 0).sum()
    assert found["non_iso_dates"] == (~raw.invoice_date.str.fullmatch(r"\d{4}-\d{2}-\d{2}")).sum()


FAULTS = {
    "orphan_keys": "UPDATE fact_invoices SET customer_key = 99999 WHERE invoice_line_key = 1",
    "net_amount_mismatch": "UPDATE fact_invoices SET net_amount = net_amount + 5 WHERE invoice_line_key = 1",
    "price_above_contract": """UPDATE fact_invoices SET invoiced_unit_price = list_price + 10, discount_pct = 0,
                                   net_amount = quantity * (list_price + 10) WHERE invoice_line_key = 1""",
    "rebate_before_invoice": """UPDATE fact_invoices SET rebate_date_key = 20240101
                                WHERE invoice_date_key > 20240601 AND rebate_date_key IS NOT NULL LIMIT 1""",
    "return_without_sale": """UPDATE fact_invoices r JOIN (
            SELECT f.invoice_line_key, MIN(p.product_key) AS never_bought
            FROM fact_invoices f JOIN dim_product p
              ON NOT EXISTS (SELECT 1 FROM fact_invoices s
                             WHERE s.customer_key = f.customer_key AND s.product_key = p.product_key)
            WHERE f.is_return = 1 GROUP BY f.invoice_line_key LIMIT 1) x USING (invoice_line_key)
        SET r.product_key = x.never_bought""",
    "month_without_sales": "DELETE FROM fact_invoices WHERE invoice_date_key BETWEEN 20250601 AND 20250630",
    "too_few_rows": "DELETE FROM fact_invoices WHERE invoice_line_key % 5 = 0 AND is_return = 0",
}


@pytest.mark.parametrize("check", FAULTS)
def test_each_fact_check_catches_its_own_fault(conn, counts, check):
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS = 0")
            assert cur.execute(FAULTS[check]) >= 1
        failed = _failed_errors(conn)
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS = 1")
    # Deleting sales also removes the sale behind some returns.
    allowed = {check, "return_without_sale"} if check in ("too_few_rows", "month_without_sales") else {check}
    assert check in failed and failed <= allowed


def test_duplicate_key_check_works_without_the_unique_index(conn, counts):
    try:
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE fact_invoices DROP INDEX uq_invoice_line")
            cur.execute("""UPDATE fact_invoices a JOIN fact_invoices b ON b.invoice_line_key = 2
                           SET a.invoice_no = b.invoice_no, a.line_no = b.line_no WHERE a.invoice_line_key = 1""")
        assert _failed_errors(conn) == {"duplicate_keys"}
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE fact_invoices ADD UNIQUE KEY uq_invoice_line (invoice_no, line_no)")


def _failed_errors(conn):
    with pytest.raises(DataQualityError) as err:
        run_dq_checks(conn, "fact", record=False)
    result = err.value.results
    return set(result[(result.severity == "ERROR") & (result.status == "FAIL")].check_name)


# ---------- Views ----------

def test_waterfall_steps_add_up_to_every_subtotal(conn, counts):
    steps = query(conn, "SELECT * FROM vw_margin_waterfall").astype({"amount": float})
    for _, cell in steps.sort_values("step_no").groupby(["yr_month", "tier", "region"]):
        running = 0.0
        for step in cell.itertuples():
            if step.step_type == "SUBTOTAL" and step.step_no > 1:
                assert abs(running - step.amount) <= 0.01, step
            else:
                running += step.amount


def test_waterfall_closes_over_all_rows(conn, counts):
    r = query(conn, """SELECT SUM(list_revenue) - SUM(tier_discount_amt + drift_amt + authorized_disc_amt + unauth_amt
                              + contract_rebate_amt + excess_rebate_amt + absorbed_freight_amt + unbilled_freight_amt
                              + cost_of_goods) AS remainder, SUM(pocket_margin) AS pocket_margin
                       FROM vw_line_economics""").astype(float)
    assert abs(r.remainder[0] - r.pocket_margin[0]) <= 1.00


def test_only_leakage_falls_in_the_dashboard_waterfall(conn, counts):
    """Power BI gives every falling step one colour, so each allowed deduction must sit in the opening bar."""
    table = (ROOT / "dashboard/PricingLeakage.SemanticModel/definition/tables/margin_waterfall.tmdl").read_text("utf-8")
    shown = {int(n) for n in re.search(r"\[step_no\] IN \{([\d, ]+)\}", table)[1].split(",")}
    groups = [{int(n) for n in found.split(",")} for found in re.findall(r"List\.Contains\(\{([\d, ]+)\}", table)]
    assert len(groups) == 2 and groups[0] == groups[1]      # the name and the sort order agree
    steps = query(conn, """SELECT step_no, step_type, SUM(amount) AS amount FROM vw_margin_waterfall
                           GROUP BY step_no, step_type""").astype({"amount": float}).set_index("step_no")
    assert set(steps.index[steps.step_type == "LEAKAGE"]) == shown - groups[0]
    assert abs(steps.amount[sorted(shown)].sum() - steps.amount[14]) <= 0.01


def test_detected_leakage_matches_the_answer_key(conn, counts, dirs):
    summary, _ = reconcile(conn, dirs[1])
    assert set(LEAK_COLS) <= set(summary.index)
    assert ((summary.detected / summary.observable - 1).abs() <= 0.01).all()


def test_no_line_is_wrongly_flagged_or_missed(conn, counts, dirs):
    _, lines = reconcile(conn, dirs[1])
    # A cent of rounding on the unit price is the most a line may differ by.
    for col in LEAK_COLS:
        injected, detected = lines[f"{col}_key"], lines[col]
        assert not ((injected == 0) & (detected != 0)).any(), f"false positives in {col}"
        assert not ((injected.abs() > 0.02) & (detected == 0)).any(), f"missed lines in {col}"


def test_unknown_freight_never_becomes_leakage(conn, counts):
    assert scalar(conn, "SELECT COUNT(*) FROM vw_line_economics WHERE freight_known = 0") > 0
    assert scalar(conn, """SELECT COUNT(*) FROM vw_line_economics
                           WHERE freight_known = 0 AND unbilled_freight_amt <> 0""") == 0


def test_freight_included_accounts_always_bear_their_freight_cost(conn, counts):
    """Their terms say who pays, so a blank freight_billed hides nothing."""
    r = query(conn, """SELECT SUM(f.freight_cost - COALESCE(f.freight_billed, 0)) AS paid,
                              SUM(v.absorbed_freight_amt) AS absorbed, SUM(v.freight_known = 0) AS blanks
                       FROM vw_line_economics v JOIN fact_invoices f USING (invoice_line_key)
                       WHERE v.freight_terms = 'INCLUDED'""").iloc[0]
    assert r.blanks > 0 and r.absorbed == r.paid


def test_every_view_reports_the_same_total_leakage(conn, counts):
    totals = view_totals(conn)
    assert len(totals) == 4 and len(set(totals.values())) == 1


def test_unauthorized_discount_ties_across_views(conn, counts):
    by_rep = scalar(conn, "SELECT SUM(unauth_amt) FROM vw_discount_variance")
    assert by_rep == scalar(conn, "SELECT unauth_amt FROM vw_leakage_kpis")


def test_only_the_line_view_reads_the_fact_table(conn, counts):
    """The other four views must build on vw_line_economics, so they cannot disagree with it."""
    views = query(conn, """SELECT table_name AS name, view_definition AS body FROM information_schema.views
                           WHERE table_schema = DATABASE() AND table_name IN ('vw_line_economics',
                           'vw_margin_waterfall', 'vw_discount_variance', 'vw_leakage_kpis', 'vw_leakage_by_account')""")
    readers = {v.name for v in views.itertuples() if "fact_invoices" in v.body}
    assert len(views) == 5 and readers == {"vw_line_economics"}


def test_kpis_match_an_independent_pandas_calculation(conn, counts, data):
    kpi = query(conn, "SELECT * FROM vw_leakage_kpis").iloc[0]
    df = (data.invoices.merge(data.customers, on="customer_id")
              .merge(data.reps[["rep_id", "max_discount_pct"]], on="rep_id"))
    sales = df[df.quantity > 0]
    breach = (sales.discount_pct > sales.max_discount_pct + 0.0005) & (sales.approval_code == "")
    assert float(kpi.net_invoice_revenue) == pytest.approx(df.net_amount.sum(), abs=0.01)
    assert float(kpi.price_realization) == pytest.approx(
        df.net_amount.sum() / (df.quantity * df.list_price).sum(), abs=1e-6)
    assert float(kpi.unauth_discount_rate) == pytest.approx(breach.sum() / (sales.discount_pct > 0).sum(), abs=1e-4)


def test_accounts_are_ranked_and_shares_add_to_one(conn, counts):
    acc = query(conn, "SELECT * FROM vw_leakage_by_account ORDER BY leakage_rank")
    assert len(acc) == 150 and acc.total_leakage_amt.is_monotonic_decreasing
    assert float(acc.leakage_share.sum()) == pytest.approx(1, abs=1e-3)
    assert float(acc.cumulative_share.iloc[-1]) == pytest.approx(1, abs=1e-6)
