"""Milestone 4 checks: filling {{tokens}} from computed summaries."""
import pytest

from render import render

DATA = {"kpis": {"total": 4938784.55, "small": 149844.4, "rate": 0.020886, "months": 24, "name": "Gold"},
        "list": [{"name": "First"}]}


@pytest.mark.parametrize("token, expected", [
    ("{{kpis.total|usd}}", "$4,938,785"),
    ("{{kpis.total|usdm}}", "$4.94M"),
    ("{{kpis.small|usdm}}", "$150K"),
    ("{{kpis.rate|pct}}", "2.1%"),
    ("{{kpis.rate|pct2}}", "2.09%"),
    ("{{ kpis.months|int }}", "24"),
    ("{{kpis.rate|dec2}}", "0.02"),
    ("{{kpis.name}}", "Gold"),
    ("{{list.0.name}}", "First"),
])
def test_formats(token, expected):
    assert render(f"a {token} b", DATA) == f"a {expected} b"


@pytest.mark.parametrize("bad", ["{{kpis.nope}}", "{{list.7.name}}", "{{kpis}}", "{{kpis.total}}",
                                 "{{kpis.total|euros}}", "{{kpis.name|usd}}", "{{kpis.total", "{{}}"])
def test_anything_unresolved_is_an_error(bad):
    with pytest.raises(KeyError):
        render(bad, DATA)
