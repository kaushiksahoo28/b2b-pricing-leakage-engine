"""The pipeline works on data it has not seen: other years, shorter periods, fewer rows, wrong files."""
import numpy as np
import pandas as pd
import pytest

from churn import MIN_LOST_ACCOUNTS, build_panel, fit_churn
from config import CFG, LEAK_COLS, ROOT
from conftest import scratch_database
from db import query
from elasticity_model import load_lines
from export_bi import README_TEMPLATE, SUMMARIES, export_all, load_summaries
from generate_data import FILES, _write_csv
from inject_defects import inject_defects
from load_mysql import DataQualityError, load_all
from reconcile import reconcile
from render import render
from run_questions import build_document, parse_questions, run_questions

FOUR_YEARS = pd.Timedelta(days=1461)        # keeps 29 February in place


@pytest.fixture(scope="module", autouse=True)
def small_files_allowed():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("MIN_INVOICE_LINES", "1000")
        yield


def write_files(data, invoices, folder):
    keys = pd.MultiIndex.from_frame(invoices[["invoice_no", "line_no"]])
    labels = data.labels[pd.MultiIndex.from_frame(data.labels[["invoice_no", "line_no"]]).isin(keys)]
    raw = inject_defects(invoices.reset_index(drop=True), np.random.default_rng(CFG.seed))
    folder.mkdir(parents=True, exist_ok=True)
    for name, df in zip(FILES["raw"], (data.customers, data.products, data.reps, raw)):
        _write_csv(df, folder / name)
    _write_csv(labels, folder / FILES["truth"][0])
    return folder


def later(invoices):
    return invoices.assign(invoice_date=invoices.invoice_date + FOUR_YEARS,
                           rebate_posted_date=invoices.rebate_posted_date + FOUR_YEARS)


@pytest.fixture(scope="module")
def other_years(data, tmp_path_factory):
    folder = write_files(data, later(data.invoices), tmp_path_factory.mktemp("years") / "raw")
    with scratch_database("years") as conn:
        load_all(conn, folder)
        yield conn, folder


@pytest.fixture(scope="module")
def short_and_small(data, tmp_path_factory):
    """Seven months from 40 accounts."""
    inv = later(data.invoices)
    inv = inv[(inv.invoice_date < "2028-08-01") & inv.customer_id.isin(data.customers.customer_id[:40])]
    folder = write_files(data, inv, tmp_path_factory.mktemp("small") / "raw")
    with scratch_database("small") as conn:
        load_all(conn, folder)
        yield conn, folder


def test_calendar_follows_the_data(other_years, short_and_small):
    span = "SELECT MIN(full_date), MAX(full_date) FROM dim_date"
    assert [str(d) for d in query(other_years[0], span).iloc[0]] == ["2028-01-01", "2030-03-31"]
    first, last = query(short_and_small[0], span).iloc[0]
    assert str(first) == "2028-01-01" and "2028-07-31" <= str(last) <= "2028-10-31"


@pytest.mark.parametrize("fixture", ["other_years", "short_and_small"])
def test_leakage_is_found_exactly(fixture, request):
    conn, folder = request.getfixturevalue(fixture)
    summary, lines = reconcile(conn, folder)
    assert (summary.detected / summary.observable - 1).abs().max() < 0.001
    for col in LEAK_COLS:
        assert ((lines[f"{col}_key"] != 0) == (lines[col] != 0)).all(), col


def test_everything_can_be_exported_for_other_years(other_years, tmp_path):
    export_all(other_years[0], tmp_path / "processed", tmp_path / "outputs", tmp_path / "KPI_SPEC.md")
    summaries = load_summaries(tmp_path / "outputs" / "summary")
    assert set(summaries) == set(SUMMARIES)
    assert summaries["kpis"]["first_month"] == "January 2028"
    trend = summaries["leakage"]["trend"]
    assert (trend["months"], trend["previous_end"], trend["latest_end"]) == (12, "December 2028", "December 2029")
    readme = render(README_TEMPLATE.read_text(encoding="utf-8"), summaries)
    assert "December 2029" in readme and "December 2025" not in readme


def test_periods_are_equal_halves_when_there_is_less_than_two_years(short_and_small):
    months = query(short_and_small[0], "SELECT period, COUNT(*) AS n, MAX(yr_month) AS last_month "
                                       "FROM vw_compare_months GROUP BY period").set_index("period")
    assert months.n.to_dict() == {"previous": 3, "latest": 3}
    assert months.last_month.to_dict() == {"previous": "2028-04", "latest": "2028-07"}


@pytest.mark.parametrize("fixture", ["other_years", "short_and_small"])
def test_business_questions_work_on_other_data(fixture, request):
    document = build_document(run_questions(request.getfixturevalue(fixture)[0], parse_questions()))
    assert document.count("**Finding:**") == 12
    assert "2024" not in document and "2025" not in document


def test_a_question_with_no_rows_still_gets_a_finding():
    question = parse_questions()[4]
    assert "Nothing in the data matches" in build_document([(question, [])])


def test_too_little_churn_gives_a_clear_message(short_and_small):
    with pytest.raises(SystemExit, match=f"at least {MIN_LOST_ACCOUNTS} accounts"):
        fit_churn(build_panel(load_lines(short_and_small[0])))


def test_minimum_size_is_a_setting(short_and_small, monkeypatch):
    conn, folder = short_and_small
    monkeypatch.setenv("MIN_INVOICE_LINES", "1000000")
    with pytest.raises(DataQualityError, match="too_few_rows"):
        load_all(conn, folder)
    monkeypatch.setenv("MIN_INVOICE_LINES", "many")
    with pytest.raises(SystemExit, match="MIN_INVOICE_LINES"):
        load_all(conn, folder)


def test_a_missing_column_is_named_and_extra_columns_are_ignored(short_and_small, tmp_path):
    conn, folder = short_and_small
    before = query(conn, "SELECT COUNT(*) FROM fact_invoices").iloc[0, 0]
    for path in folder.glob("*.csv"):
        (tmp_path / path.name).write_bytes(path.read_bytes())
    invoices = pd.read_csv(folder / "invoices_raw.csv", dtype=str, keep_default_na=False)
    invoices.rename(columns={"quantity": "qty"}).to_csv(tmp_path / "invoices_raw.csv", index=False)
    with pytest.raises(SystemExit, match="invoices_raw.csv.*missing.*quantity.*qty"):
        load_all(conn, tmp_path)
    invoices.assign(sales_channel="web").to_csv(tmp_path / "invoices_raw.csv", index=False)
    assert load_all(conn, tmp_path)["fact_invoices"] == before


def test_an_impossible_year_stops_the_load_and_names_the_row(short_and_small, tmp_path):
    conn, folder = short_and_small
    for path in folder.glob("*.csv"):
        (tmp_path / path.name).write_bytes(path.read_bytes())
    invoices = pd.read_csv(folder / "invoices_raw.csv", dtype=str, keep_default_na=False)
    invoices.loc[0, "invoice_date"] = "2208-01-03"
    invoices.to_csv(tmp_path / "invoices_raw.csv", index=False)
    with pytest.raises(DataQualityError, match=f"unparseable_dates.*{invoices.invoice_no[0]}"):
        load_all(conn, tmp_path)


def test_no_year_is_fixed_in_the_sql():
    for path in (ROOT / "sql").glob("*.sql"):
        assert "2024" not in path.read_text(encoding="utf-8").replace("2024-03-05", ""), path.name


def test_a_handful_of_accounts_without_billable_freight_still_gets_every_kpi(data, tmp_path, monkeypatch):
    """Fewer than ten accounts, and none that should be billed for freight."""
    monkeypatch.setenv("MIN_INVOICE_LINES", "1")
    customers = data.customers[data.customers.freight_terms == "INCLUDED"].head(3)
    invoices = data.invoices[data.invoices.customer_id.isin(customers.customer_id)]
    folder = write_files(data._replace(customers=customers), invoices, tmp_path / "raw")
    with scratch_database("tiny") as conn:
        load_all(conn, folder)
        kpis = query(conn, "SELECT * FROM vw_leakage_kpis").iloc[0]
    assert kpis.notna().all()
    assert kpis.top10_account_share == 1 and kpis.freight_coverage == 1
