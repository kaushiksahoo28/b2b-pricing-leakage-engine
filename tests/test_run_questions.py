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
    assert sum(r["leakage_2024"] + r["leakage_2025"] for r in results[3]) == pytest.approx(total, abs=10)
    assert -sum(r["amount"] for r in results[1] if r["step_type"] == "LEAKAGE") == pytest.approx(total, abs=5)


def test_the_words_in_each_finding_are_true(results):
    r = results
    assert r[2][-1]["leakage_rate"] > r[2][0]["leakage_rate"]                          # getting worse
    assert r[3][0]["change_amount"] > 0 and all(x["change_amount"] < 0 for x in r[3][1:])
    assert r[3][0]["leakage_2024"] + r[3][0]["leakage_2025"] < max(
        x["leakage_2024"] + x["leakage_2025"] for x in r[3])                           # not the largest type
    assert r[4][1]["share_of_accounts"] > 0.5
    assert all(x["has_price_drift"] == "Yes" for x in r[5])
    assert all(x["direction"] == "Worse" for x in r[6][:2])
    assert all(x["breach_rate"] > 0.5 for x in r[7][:3]) and r[7][3]["breach_rate"] < 0.5
    assert all(x["months_drifting"] >= 6 for x in r[8])
    tiers = ("platinum_margin", "gold_margin", "silver_margin")
    assert all(r[9][0][t] == min(x[t] for x in r[9]) for t in tiers)
    assert all(x["platinum_margin"] == min(x[t] for t in tiers) for x in r[9])
    assert r[10][0]["reason"] == "Profitable without leakage" and r[10][0]["sales_lines"] > r[10][1]["sales_lines"]
    assert r[11][0]["share_of_tier"] == max(x["share_of_tier"] for x in r[11])
    rates = [x["underbilled_rate"] for x in r[12]]
    assert max(rates) - min(rates) < 0.02
    assert (rates[0], rates[-1]) == (max(rates), min(rates))                           # the range quoted in Q12
    assert r[12][0]["billable_lines"] == max(x["billable_lines"] for x in r[12])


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
