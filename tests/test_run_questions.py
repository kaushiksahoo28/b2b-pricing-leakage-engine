"""The business questions run, their findings hold, and docs/SQL_ANALYSIS.md is up to date."""
import re

import pytest

from config import ROOT
from render import TOKEN
from run_questions import DOC, build_document, parse_questions, run_questions


@pytest.fixture(scope="module")
def questions():
    return parse_questions()


@pytest.fixture(scope="module")
def results(conn, counts, questions):
    return {q.number: rows for q, rows in run_questions(conn, questions)}


def test_file_has_twelve_complete_questions_in_order(questions):
    assert [q.number for q in questions] == list(range(1, 13))
    assert all(q.title.endswith("?") and q.skills and q.finding and q.sql.upper().startswith(("SELECT", "WITH"))
               for q in questions)


def test_findings_have_no_typed_metrics(questions):
    for q in questions:
        assert re.findall(r"\$\s?\d|\d[\d.,]*\s?%", TOKEN.sub("", q.finding)) == [], q.number


def test_totals_agree_with_the_kpi_view(results, conn):
    from db import query
    total = float(query(conn, "SELECT total_leakage_amt FROM vw_leakage_kpis").iloc[0, 0])
    assert sum(r["leakage"] for r in results[2]) == pytest.approx(total, abs=15)       # rows are rounded to $1
    assert sum(r["previous_period"] + r["latest_period"] for r in results[3]) == pytest.approx(total, abs=10)
    assert -sum(r["amount"] for r in results[1] if r["step_type"] == "LEAKAGE") == pytest.approx(total, abs=5)


def test_rows_are_in_the_order_the_findings_rely_on(results):
    r = results
    assert [x["yr_month"] for x in r[2]] == sorted(x["yr_month"] for x in r[2])
    assert abs(r[3][0]["change_amount"]) == max(abs(x["change_amount"]) for x in r[3])
    assert r[4][1]["leakage_share"] == 0.8
    for number, column in ((5, "change_points"), (6, "latest_gap"), (7, "unauthorized"), (8, "drift_cost"),
                           (10, "sales_lines"), (11, "monthly_revenue_lost"), (12, "unbilled_freight")):
        assert r[number][0][column] == max(x[column] for x in r[number]), number
    assert r[9][0]["all_tiers"] == min(x["all_tiers"] for x in r[9])


def test_no_drifted_account_returned_to_contract_price(conn, counts):
    from db import query
    back = query(conn, """WITH started AS (SELECT customer_id, MIN(yr_month) AS first_month
                                           FROM vw_line_economics WHERE drift_amt <> 0 GROUP BY customer_id)
                          SELECT COUNT(*) FROM vw_line_economics v JOIN started s ON s.customer_id = v.customer_id
                          WHERE v.yr_month > s.first_month AND v.is_return = 0 AND v.drift_amt = 0""").iloc[0, 0]
    assert back == 0


def test_committed_document_is_current(conn, counts, questions):
    assert DOC == ROOT / "docs" / "SQL_ANALYSIS.md"
    assert DOC.read_text(encoding="utf-8") == build_document(run_questions(conn, questions))
