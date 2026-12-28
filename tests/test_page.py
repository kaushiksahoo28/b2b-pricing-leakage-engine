"""The live browser page: every figure on it comes from outputs/summary, and it holds summary data only."""
import json
import re
from html import unescape

import pytest

from build_page import PAGE, PAGE_TEMPLATE, build_page
from config import ROOT
from export_bi import OUTPUTS_DIR
from render import FORMATS, TOKEN, load_summaries

REPO = "https://github.com/kaushiksahoo28/b2b-pricing-leakage-engine"
AMOUNT = re.compile(r"−?\$\d(?:[\d.,]*\d)?[MK]?|\d(?:[\d.,]*\d)?%")


@pytest.fixture(scope="module")
def page():
    return PAGE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def summaries():
    return load_summaries(OUTPUTS_DIR / "summary")


def _section(page: str, name: str) -> str:
    return re.search(rf'<section id="{name}".*?</section>', page, re.DOTALL).group()


def _text(html: str) -> str:
    html = re.sub(r"<(style|script)\b.*?</\1>", " ", html, flags=re.DOTALL)
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def _rows(html: str) -> list[str]:
    return [_text(row) for row in re.findall(r"<(?:li|tr)\b.*?</(?:li|tr)>", html, re.DOTALL)]


def _embedded(page: str) -> dict:
    return json.loads(re.search(r'<script type="application/json" id="recovery-data">(.*?)</script>', page,
                                re.DOTALL).group(1))


def _numbers(x):
    if isinstance(x, dict):
        x = list(x.values())
    if isinstance(x, list):
        for value in x:
            yield from _numbers(value)
    elif isinstance(x, (int, float)):
        yield x


def _millions(x: float) -> str:
    return f"${x / 1e6:.2f}M"


def test_committed_page_matches_the_committed_summaries(page, summaries):
    """Fails when the summaries or the template changed and build_page.py was not rerun."""
    assert page == build_page(summaries)


def test_headline_cards_match_the_summaries(page, summaries):
    k, cards = summaries["kpis"], _text(_section(page, "headline"))
    for value in (FORMATS["usdm"](k["total_leakage_amt"]), FORMATS["pct2"](k["leakage_rate"]),
                  FORMATS["pct2"](k["pocket_margin_pct"]),
                  FORMATS["usdm"](summaries["recovery"]["scenarios"]["base"]["r100"]["net"])):
        assert value in cards


def test_waterfall_matches_the_summaries_and_closes(page, summaries):
    k, html = summaries["kpis"], _section(page, "waterfall")
    steps = [k["drift_amt"], k["unauth_amt"], k["excess_rebate_amt"], k["unbilled_freight_amt"]]
    opening = k["pocket_margin"] + sum(steps)
    shown = [AMOUNT.findall(row)[0] for row in _rows(html)]
    assert shown == [_millions(opening), *("−" + _millions(s) for s in steps), _millions(k["pocket_margin"])]

    bars = [(kind, float(left), float(width)) for kind, left, width in
            re.findall(r'class="bar (\w+)" style="left:([\d.]+)%;width:([\d.]+)%"', html)]
    assert [b[0] for b in bars] == ["neutral", "leak", "leak", "leak", "leak", "margin"]   # only leakage is orange
    assert bars[0][1:] == (0, 100) and bars[-1][1] == 0                                    # both totals start at zero
    for (_, left, width), value in zip(bars, [opening, *steps, k["pocket_margin"]]):
        assert width == pytest.approx(value / opening * 100, abs=0.001)
    edge = 100.0
    for _, left, width in bars[1:-1]:
        assert left + width == pytest.approx(edge, abs=0.01)
        edge = left
    assert edge == pytest.approx(bars[-1][2], abs=0.01)


def test_rep_rows_match_the_summaries(page, summaries):
    reps, html = summaries["leakage"]["by_rep"], _section(page, "reps")
    rows = _rows(html)
    assert len(rows) == len(reps) == summaries["leakage"]["top_unauthorized_reps"]["total_reps"]
    for row, rep in zip(rows, reps):
        assert rep["name"] in row
        assert AMOUNT.findall(row) == [FORMATS["usdm"](rep["amount"]), FORMATS["usdm"](rep["unauthorized"])]
    largest = max(r["amount"] for r in reps)
    for kind, key in (("leak", "unauthorized"), ("neutral", "other")):
        widths = [float(w) for w in re.findall(rf'class="bar {kind}" style="left:[\d.]+%;width:([\d.]+)%"', html)]
        assert widths == pytest.approx([r[key] / largest * 100 for r in reps], abs=0.001)


def test_rep_totals_add_up(summaries):
    reps, kpis = summaries["leakage"]["by_rep"], summaries["kpis"]
    assert sum(r["amount"] for r in reps) == pytest.approx(kpis["total_leakage_amt"], abs=0.2)
    assert sum(r["unauthorized"] for r in reps) == pytest.approx(kpis["unauth_amt"], abs=0.2)
    assert all(r["unauthorized"] + r["other"] == pytest.approx(r["amount"], abs=0.011) for r in reps)
    assert [r["amount"] for r in reps] == sorted((r["amount"] for r in reps), reverse=True)


def test_account_rows_match_the_summaries(page, summaries):
    accounts = summaries["leakage"]["top_accounts"]
    rows = _rows(_section(page, "accounts"))[1:]           # the first row is the header
    assert len(rows) == len(accounts)
    for row, a in zip(rows, accounts):
        assert all(a[key] in row for key in ("name", "tier", "region"))
        assert AMOUNT.findall(row) == [FORMATS["usdm"](a["amount"]), FORMATS["pct"](a["leakage_rate"])]


def test_recovery_controls_cover_every_scenario_and_share_in_the_summaries(page, summaries):
    expected, data = summaries["recovery"]["scenarios"], _embedded(page)
    assert set(data) == set(expected)
    for scenario, rates in expected.items():
        assert set(data[scenario]) == set(rates)
        for rate, source in rates.items():
            cell = data[scenario][rate]
            for key in ("gross", "volume_loss", "churn_loss", "net", "net_per_year"):
                sign = "−" if key.endswith("loss") and source[key] else ""
                assert cell[key] == {"value": source[key], "text": sign + FORMATS["usdm"](source[key])}
    html = _section(page, "recovery")
    assert re.findall(r'name="scenario" value="(\w+)"', html) == list(expected)
    assert re.findall(r'name="share" value="(\w+)"', html) == list(expected["base"])


def test_every_visible_amount_comes_from_the_summaries(page, summaries):
    """Catches a figure typed into the template as well as one that is out of date."""
    k = summaries["kpis"]
    allowed = {f(n) for n in _numbers(summaries) for f in FORMATS.values()}
    allowed |= {_millions(n) for n in [*_numbers(k), k["pocket_margin"] + k["total_leakage_amt"]]}
    allowed |= {f"{rate[1:]}%" for rate in summaries["recovery"]["scenarios"]["base"]}
    visible = _text(re.sub(r'<div class="axis".*?</div>', "", page, flags=re.DOTALL))
    found = AMOUNT.findall(visible)
    assert len(found) > 50
    assert [a for a in found if a.lstrip("−") not in allowed] == []


def test_template_has_no_typed_metrics():
    prose = _text(TOKEN.sub("", PAGE_TEMPLATE.read_text(encoding="utf-8")))
    assert re.findall(r"\d", prose.replace("B2B", "")) == []


def test_page_says_the_data_is_synthetic_before_any_figure(page):
    text = _text(page[page.index("<body"):])
    assert text.lower().index("data is synthetic") < AMOUNT.search(text).start()


def test_page_is_self_contained_and_has_no_invoice_lines(page):
    assert re.findall(r"<(?:link|img|iframe)\b(?![^>]*\"data:)|<script[^>]*\bsrc=|@import|url\(|fetch\(", page) == []
    assert re.findall(r"INV-\d|invoice_no|invoice_line|approval_code|customer_id", page) == []
    assert len(page.encode("utf-8")) < 100_000


def test_code_and_power_bi_links_appear_at_the_top_and_the_bottom(page):
    pbix = "dashboard/PricingLeakage.pbix"
    assert (ROOT / pbix).exists()
    for part in (page[page.index("<header"):page.index("</header>")], page[page.index("<footer"):]):
        assert re.search(rf'<a [^>]*href="{REPO}"[^>]*>View the code on GitHub</a>', part)
        assert re.search(rf'<a [^>]*href="{REPO}/raw/main/{pbix}"[^>]*>Download the Power BI file</a>', part)


def test_author_is_named_at_the_top_and_the_bottom(page):
    author = 'Built by <a href="https://github.com/kaushiksahoo28">Kaushik Sahoo</a>'
    assert author in page[page.index("<header"):page.index("</header>")]
    assert author in page[page.index("<footer"):]


def test_pocket_margin_is_explained_under_the_waterfall_title(page):
    assert "Pocket margin is what the distributor keeps after discounts, rebates, freight and the cost of goods." \
        in _section(page, "waterfall")


def test_github_pages_serves_the_folder_without_processing_it():
    assert (ROOT / "docs" / ".nojekyll").exists()
