"""Milestone 4 checks: BI exports, summaries and the KPI specification."""
import json
import re

import pandas as pd
import pytest

from config import ROOT
from db import query
from export_bi import SPEC_TEMPLATE, SUMMARIES, export_all, load_summaries
from render import render

CSVS = {"fact_line_economics", "dim_customer", "dim_product", "dim_rep", "dim_date", "margin_waterfall",
        "discount_variance", "recovery_scenarios", "guardrails"}


@pytest.fixture(scope="module")
def out(conn, counts, tmp_path_factory):
    root = tmp_path_factory.mktemp("export")
    export_all(conn, root / "processed", root / "outputs", root / "KPI_SPEC.md")
    return root


@pytest.fixture(scope="module")
def summaries(out):
    return load_summaries(out / "outputs" / "summary")


@pytest.fixture(scope="module")
def tables(out):
    return {p.stem: pd.read_csv(p) for p in (out / "processed").glob("*.csv")}


@pytest.fixture(scope="module")
def star(tables):
    f = tables["fact_line_economics"]
    joined = f
    for dim, key in (("dim_customer", "customer_key"), ("dim_product", "product_key"), ("dim_rep", "rep_key")):
        joined = joined.merge(tables[dim], on=key, validate="m:1", suffixes=("", f"_{dim}"))
    assert len(joined) == len(f)
    return joined


def test_all_files_are_written(out, tables):
    assert set(tables) == CSVS
    assert {p.name for p in (out / "outputs" / "charts").iterdir()} == {
        "waterfall.png", "leakage_by_rep.png", "recovery_scenarios.png"}
    assert {p.stem for p in (out / "outputs" / "summary").iterdir()} == set(SUMMARIES)


def test_every_kpi_can_be_rebuilt_from_the_fact_csv(star, summaries):
    k = summaries["kpis"]
    sums = {"list_revenue": "list_revenue", "contract_revenue": "contract_revenue", "net_amount": "net_invoice_revenue",
            "pocket_revenue": "pocket_revenue", "pocket_margin": "pocket_margin", "drift_amt": "drift_amt",
            "unauth_amt": "unauth_amt", "excess_rebate_amt": "excess_rebate_amt",
            "unbilled_freight_amt": "unbilled_freight_amt", "total_leakage_amt": "total_leakage_amt"}
    for column, name in sums.items():
        assert star[column].sum() == pytest.approx(k[name], abs=0.01), name
    sales, leak = star[star.is_return == 0], star.total_leakage_amt
    prepaid = star[star.freight_terms == "PREPAID_ADD"]
    ratios = {
        "leakage_rate": leak.sum() / star.contract_revenue.sum(),
        "price_realization": star.net_amount.sum() / star.list_revenue.sum(),
        "pocket_margin_pct": star.pocket_margin.sum() / star.pocket_revenue.sum(),
        "unauth_discount_rate": sales.is_breach.sum() / (sales.discount_pct > 0).sum(),
        "freight_coverage": prepaid.freight_known.mean(),
        "top10_account_share": leak.groupby(star.customer_key).sum().nlargest(10).sum() / leak.sum(),
        "top3_rep_share": leak.groupby(star.rep_key).sum().nlargest(3).sum() / leak.sum(),
    }
    for name, value in ratios.items():
        assert value == pytest.approx(k[name], abs=2e-6), name
    assert len(star) == k["invoice_lines"]
    assert set(k) == {*sums.values(), *ratios, "invoice_lines", "accounts", "months", "first_month", "last_month"}


def test_discount_variance_can_be_rebuilt_from_the_fact_csv(star, tables):
    s = star[star.is_return == 0]
    value, gross = s.gross_invoiced * s.discount_pct, s.gross_invoiced
    keys = [s.rep_id, s.tier]
    mean = value.groupby(keys).sum() / gross.groupby(keys).sum()
    tier = value.groupby(s.tier).sum() / gross.groupby(s.tier).sum()
    v = tables["discount_variance"].set_index(["rep_id", "tier"])
    assert (v.weighted_avg_discount_pct - mean).abs().max() < 2e-6
    assert (v.stddev_discount_pct - s.discount_pct.groupby(keys).std()).abs().max() < 2e-6
    breach = s.is_breach.groupby(keys).sum() / (s.discount_pct > 0).groupby(keys).sum()
    assert (v.breach_rate - breach).abs().max() < 2e-6
    assert (v.gap_to_tier_avg_pct - mean.sub(tier, level="tier")).abs().max() < 2e-6


def test_csvs_are_utf8_with_iso_dates_and_empty_nulls(out, tables, conn):
    raw = (out / "processed" / "fact_line_economics.csv").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and raw.decode("utf-8")
    text = pd.read_csv(out / "processed" / "fact_line_economics.csv", dtype=str, keep_default_na=False)
    nulls = query(conn, "SELECT COUNT(*) FROM fact_invoices WHERE rebate_date_key IS NULL").iloc[0, 0]
    assert (text.rebate_date_key == "").sum() == nulls > 0
    assert text.rebate_date_key.str.fullmatch(r"\d{8}|").all()        # no 20240216.0
    assert not text.isin(["NaN", "nan", "None", "NULL"]).any().any()
    assert tables["dim_date"].full_date.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all()


def test_every_foreign_key_has_its_dimension_row(tables):
    f = tables["fact_line_economics"]
    for key, dim, target in (("customer_key", "dim_customer", "customer_key"), ("rep_key", "dim_rep", "rep_key"),
                             ("product_key", "dim_product", "product_key"), ("invoice_date_key", "dim_date", "date_key"),
                             ("rebate_date_key", "dim_date", "date_key")):
        assert f[key].dropna().isin(tables[dim][target]).all(), key


def test_recovery_summary_matches_the_scenario_csv(summaries, tables):
    t = tables["recovery_scenarios"].groupby(["scenario", "recovery_rate"]).net_recoverable.sum()
    for scenario in ("pessimistic", "base", "optimistic"):
        assert summaries["recovery"]["scenarios"][scenario]["r100"]["net"] == pytest.approx(t[scenario, 1.0], abs=0.5)
    assert summaries["recovery"]["guardrail"]["max_price_increase"] == \
        tables["guardrails"].max_safe_price_increase_pct.min()


def test_data_quality_counts_describe_the_loaded_lines_not_the_raw_rows(summaries, data):
    first_copy = data.raw.drop_duplicates(["invoice_no", "line_no"])
    q = summaries["data_quality"]
    assert q["discounts_recalculated"] == (first_copy.discount_pct == "").sum()
    assert q["freight_unknown"] == (first_copy.freight_billed == "").sum()
    assert q["returns_loaded"] == (first_copy.quantity.astype(int) < 0).sum()
    assert q["dates_converted"] == (~first_copy.invoice_date.str.fullmatch(r"\d{4}-\d{2}-\d{2}")).sum()
    assert q["loaded_lines"] == len(first_copy) == q["raw_rows"] - q["duplicate_rows_removed"]


def test_accounts_above_the_price_limit_can_be_rebuilt_from_the_fact_csv(star, summaries):
    by_account = star.groupby("customer_key")[["total_leakage_amt", "net_amount"]].sum()
    g = summaries["recovery"]["guardrail"]
    above = by_account.total_leakage_amt / by_account.net_amount > g["max_price_increase"]
    assert g["accounts_above_limit_at_full_recovery"] == above.sum() > 0


def test_trend_can_be_rebuilt_from_the_fact_csv(star, summaries):
    trend = summaries["leakage"]["trend"]
    year = star.invoice_date_key // 10_000          # the sample data covers two whole calendar years
    sums = star.groupby(year)[["total_leakage_amt", "contract_revenue", "drift_amt"]].sum()
    rate = sums.total_leakage_amt / sums.contract_revenue
    assert trend["direction"] == "rising" and trend["months"] == 12 and trend["driver"] == "off-tier price drift"
    assert [trend["previous_rate"], trend["latest_rate"]] == pytest.approx(rate.tolist(), abs=2e-6)
    assert [trend["previous_driver_amount"], trend["latest_driver_amount"]] == \
        pytest.approx(sums.drift_amt.tolist(), abs=0.01)


def test_power_bi_script_has_every_measure_in_the_spec():
    def squash(text):
        return re.sub(r"\s+", "", text)
    spec = SPEC_TEMPLATE.read_text(encoding="utf-8")
    script = (ROOT / "dashboard" / "measures.tmdl").read_text(encoding="utf-8")
    measures = re.findall(r"```dax\n(.+?)```", spec, re.DOTALL) + re.findall(r"`([A-Z][\w ]+ = SUM\([^`]+)`", spec)
    assert len(measures) >= 20
    for m in measures:
        name, body = m.split("=", 1)
        assert squash(f"measure '{name.strip()}' = {body}") in squash(script), name


def test_leakage_types_add_up_to_the_kpi_total(summaries):
    by_type = summaries["leakage"]["by_type"].values()
    assert sum(t["amount"] for t in by_type) == pytest.approx(summaries["kpis"]["total_leakage_amt"], abs=0.02)
    assert sum(t["share"] for t in by_type) == pytest.approx(1, abs=1e-5)
    ranked = [t["amount"] for t in summaries["leakage"]["ranked"]]
    assert ranked == sorted(ranked, reverse=True) and len(ranked) == 4


def test_kpi_spec_documents_every_kpi_and_is_never_typed_by_hand(out, summaries):
    spec = (out / "KPI_SPEC.md").read_text(encoding="utf-8")
    assert spec == render(SPEC_TEMPLATE.read_text(encoding="utf-8"), summaries)
    for name in summaries["kpis"]:
        assert f"`{name}`" in spec, name


def test_dax_and_tableau_use_only_columns_that_are_exported(tables):
    template = SPEC_TEMPLATE.read_text(encoding="utf-8")
    refs = re.findall(r"\b(fact_line_economics|dim_\w+|recovery_scenarios|guardrails)\[(\w+)\]", template)
    assert len(refs) > 20
    for table, column in refs:
        assert column in tables[table].columns, f"{table}[{column}]"


def test_committed_outputs_match_the_current_data(summaries):
    """Fails when code or data changed and export_bi.py was not rerun."""
    committed = load_summaries(ROOT / "outputs" / "summary")
    assert json.dumps(_rounded(committed), sort_keys=True) == json.dumps(_rounded(summaries), sort_keys=True)
    assert (ROOT / "docs" / "KPI_SPEC.md").read_text(encoding="utf-8") == \
        render(SPEC_TEMPLATE.read_text(encoding="utf-8"), committed)


def test_live_page_data_adds_up_to_the_kpis_and_is_current(out, summaries):
    text = (out / "outputs" / "web" / "explorer.json").read_text(encoding="utf-8")
    data, k = json.loads(text), summaries["kpis"]
    assert text == (ROOT / "outputs" / "web" / "explorer.json").read_text(encoding="utf-8")
    assert len(data["accounts"]) == k["accounts"]
    totals = [sum(cell[i] for cell in data["cells"]) for i in range(4, 11)]
    expected = [k["contract_revenue"], k["drift_amt"], k["unauth_amt"], k["excess_rebate_amt"],
                k["unbilled_freight_amt"], k["pocket_revenue"], k["pocket_margin"]]
    assert totals == pytest.approx(expected, abs=200)      # each cell is rounded to a whole dollar


def _rounded(x):
    if isinstance(x, dict):
        return {k: _rounded(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_rounded(v) for v in x]
    return round(x, 4) if isinstance(x, float) else x
