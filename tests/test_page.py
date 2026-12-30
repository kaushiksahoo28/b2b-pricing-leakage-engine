"""The live page: its figures come from outputs/, and its own leakage rules agree with the SQL views."""
import json
import os
import re
import shutil
import subprocess
from html import unescape

import pytest

from build_page import EXPLORER, PAGE, PAGE_TEMPLATE, WEB, build_page
from config import ROOT
from export_bi import OUTPUTS_DIR
from render import TOKEN, load_summaries

REPO = "https://github.com/kaushiksahoo28/b2b-pricing-leakage-engine"
AMOUNT = re.compile(r"\$\d(?:[\d.,]*\d)?[MK]?|\d(?:[\d.,]*\d)?%")
TYPES = {"drift": "drift_amt", "unauth": "unauth_amt", "rebate": "excess_rebate_amt", "freight": "unbilled_freight_amt"}


@pytest.fixture(scope="module")
def page():
    return PAGE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def summaries():
    return load_summaries(OUTPUTS_DIR / "summary")


@pytest.fixture(scope="module")
def embedded(page):
    return json.loads(re.search(r'<script type="application/json" id="project-data">(.*?)</script>', page, re.DOTALL)[1])


def _text(html: str) -> str:
    html = re.sub(r"<(style|script)\b.*?</\1>", " ", html, flags=re.DOTALL)
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def _node(script: str, *args):
    """Run JavaScript with the page's engine loaded as E, and return the JSON it prints."""
    node = shutil.which("node")
    if not node:
        if os.getenv("REQUIRE_MYSQL"):       # set in GitHub Actions, so a missing tool cannot pass unnoticed
            pytest.fail("Node.js was not found.")
        pytest.skip("Node.js was not found.")
    setup = "const fs=require('fs'),E=require(process.argv[1]),read=(f)=>fs.readFileSync(f,'utf8'),print=(x)=>console.log(JSON.stringify(x));"
    run = subprocess.run([node, "-e", setup + script, str(WEB / "engine.js"), *map(str, args)],
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


# ---------- What is on the page ----------

def test_committed_page_is_current(page, summaries):
    """Fails when the outputs or the files in src/web changed and build_page.py was not rerun."""
    assert page == build_page(summaries, json.loads(EXPLORER.read_text(encoding="utf-8")))


def test_recovery_results_match_the_summaries(embedded, summaries):
    expected = summaries["recovery"]["scenarios"]
    assert {s: set(r) for s, r in embedded["recovery"].items()} == {s: set(r) for s, r in expected.items()}
    for scenario, rates in embedded["recovery"].items():
        for rate, cell in rates.items():
            assert {"gross", "volume_loss", "churn_loss", "net", "net_per_year"} <= set(cell)
            assert cell == {key: expected[scenario][rate][key] for key in cell}


def test_no_metric_is_typed_by_hand():
    prose = _text(TOKEN.sub("", PAGE_TEMPLATE.read_text(encoding="utf-8")))
    assert re.findall(r"\d", prose.replace("B2B", "")) == []
    assert AMOUNT.findall(re.sub(r"\$\{[^}]*\}", "", (WEB / "app.js").read_text(encoding="utf-8"))) == []


def test_page_says_the_data_is_synthetic_before_the_dashboard(page):
    body = page[page.index("<body"):]
    assert body.index("The data is synthetic.") < body.index('id="dash"')


def test_page_is_self_contained_and_sends_nothing(page):
    assert re.findall(r"<(?:link|img|iframe)\b(?![^>]*\"data:)|<script[^>]*\bsrc=|@import|url\((?!\"data:)|fetch\(|XMLHttpRequest|sendBeacon", page) == []
    assert "default-src 'none'" in page and "connect-src 'none'" in page
    assert len(page.encode("utf-8")) < 400_000


def test_page_holds_totals_only_not_invoice_lines(embedded, summaries):
    assert set(embedded["data"]) == {"accounts", "reps", "categories", "periods", "cells"}
    cells = embedded["data"]["cells"]
    assert len({tuple(c[:4]) for c in cells}) == len(cells) < summaries["kpis"]["invoice_lines"] / 5
    assert "INV-" not in json.dumps(embedded)


def test_links_and_author_appear_at_the_top_and_the_bottom(page):
    pbix = "dashboard/PricingLeakage.pbix"
    assert (ROOT / pbix).exists()
    for part in (page[page.index("<header"):page.index("</header>")], page[page.index("<footer"):page.index("</footer>")]):
        assert re.search(rf'<a [^>]*href="{REPO}"[^>]*>View the code on GitHub</a>', part)
        assert re.search(rf'<a [^>]*href="{REPO}/raw/main/{pbix}"[^>]*>Download the Power BI file</a>', part)
        assert 'Built by <a href="https://github.com/kaushiksahoo28">Kaushik Sahoo</a>' in part


def test_pocket_margin_is_explained_with_the_waterfall(page):
    assert "Pocket margin is what the distributor keeps after discounts, rebates, freight and the cost of goods." in page


def test_github_pages_serves_the_folder_without_processing_it():
    assert (ROOT / "docs" / ".nojekyll").exists()


# ---------- The page's own calculations ----------

def test_page_totals_match_the_summaries(summaries):
    got = _node("""const d=JSON.parse(read(process.argv[2])),cells=E.select(d,{});
        print({total:E.totals(cells),reps:E.groupBy(cells,E.REP).map(r=>({name:d.reps[r.key],leak:r.leak,unauth:r.unauth})),
               accounts:E.groupBy(cells,E.ACCOUNT).map(a=>({name:d.accounts[a.key].name,leak:a.leak}))})""", EXPLORER)
    k = summaries["kpis"]
    assert got["total"]["leak"] == pytest.approx(k["total_leakage_amt"], abs=200)
    assert got["total"]["rate"] == pytest.approx(k["leakage_rate"], abs=1e-5)
    assert got["total"]["marginRate"] == pytest.approx(k["pocket_margin_pct"], abs=1e-5)
    reps = {r["name"]: r for r in got["reps"]}
    assert len(reps) == len(summaries["leakage"]["by_rep"])
    for rep in summaries["leakage"]["by_rep"]:
        assert reps[rep["name"]]["leak"] == pytest.approx(rep["amount"], abs=100)
        assert reps[rep["name"]]["unauth"] == pytest.approx(rep["unauthorized"], abs=100)
    accounts = {a["name"]: a["leak"] for a in got["accounts"]}
    for account in summaries["leakage"]["top_accounts"]:
        assert accounts[account["name"]] == pytest.approx(account["amount"], abs=50)


def test_filters_split_the_total_without_losing_anything():
    got = _node("""const d=JSON.parse(read(process.argv[2])),leak=f=>E.totals(E.select(d,f)).leak,sum=(l,f)=>l.reduce((s,x)=>s+leak(f(x)),0);
        const of=k=>[...new Set(d.accounts.map(a=>a[k]))],at=l=>l.map((_,i)=>i);
        print({all:leak({}),parts:[sum(of('region'),region=>({region})),sum(of('tier'),tier=>({tier})),sum(at(d.categories),category=>({category})),
          sum(at(d.reps),rep=>({rep})),sum(at(d.accounts),account=>({account})),leak({to:3})+leak({from:4}),sum(at(d.periods),p=>({from:p,to:p}))]})""", EXPLORER)
    assert got["parts"] == pytest.approx([got["all"]] * len(got["parts"]))


def test_checking_the_raw_files_in_the_browser_gives_the_same_leakage_as_mysql(dirs, summaries):
    """Drops the four raw CSVs into the page's own rules. They must agree with the SQL views to the cent."""
    files = [dirs[0] / f"{name}.csv" for name in ("customers", "products", "reps", "invoices_raw")]
    got = _node("""const t=E.combine(process.argv.slice(2).map(f=>E.parseCsv(read(f)))),r=E.analyse(t,E.guess(t.columns),0);
        const {problems,orders,...report}=r.report; print({total:E.totals(r.data.cells),report,problems:problems.length})""", *files)
    k, q = summaries["kpis"], summaries["data_quality"]
    for key, column in {**TYPES, "contract": "contract_revenue", "revenue": "pocket_revenue", "margin": "pocket_margin",
                        "leak": "total_leakage_amt"}.items():
        assert got["total"][key] == pytest.approx(k[column], abs=0.01), key
    report = got["report"]
    assert got["problems"] == 0
    assert (report["rows"], report["used"], report["duplicates"], report["returns"], report["discountsRecalculated"], report["unknownFreight"]) == \
        (q["raw_rows"], q["loaded_lines"], q["duplicate_rows_removed"], q["returns_loaded"], q["discounts_recalculated"], q["unknown_freight_lines"])


def test_a_small_file_is_checked_by_the_written_rules(tmp_path):
    """One line per case, worked out by hand."""
    path = tmp_path / "invoices.csv"
    path.write_text("customer,invoice_date,quantity,list_price,contract_discount,unit_price,discount,discount_limit,approval_code\n"
                    "At contract price,2025-01-05,10,100,10,90,0,5,\n"          # nothing wrong
                    "Below contract,2025-01-05,10,100,10,80,0,5,\n"             # drift: 10 x (90 - 80)
                    "Over the limit,2025-01-05,10,100,10,90,15,5,\n"            # unauthorized: 900 x (15% - 5%)
                    "Approved,2025-01-05,10,100,10,90,15,5,OK-1\n"              # the same discount, approved
                    "Unreadable,2025-01-05,ten,100,10,90,0,5,\n", encoding="utf-8")
    got = _node("""const t=E.parseCsv(read(process.argv[2])),r=E.analyse(t,E.guess(t.columns),0);
        print({by:Object.fromEntries(E.groupBy(r.data.cells,E.ACCOUNT).map(a=>[r.data.accounts[a.key].name,[a.drift,a.unauth]])),bad:r.report.problems.length,used:r.report.used})""", path)
    assert got["by"] == {"At contract price": [0, 0], "Below contract": pytest.approx([100, 0]),
                         "Over the limit": pytest.approx([0, 90]), "Approved": [0, 0]}
    assert (got["used"], got["bad"]) == (4, 1)


def test_sample_file_shows_every_check_and_the_file_report():
    got = _node("""const t=E.parseCsv(E.sampleCsv()),m=E.guess(t.columns),r=E.analyse(t,m,0);
        print({can:Object.values(E.checks(m,0)).map(c=>c.ok),total:E.totals(r.data.cells),duplicates:r.report.duplicates,problems:r.report.problems.length})""")
    assert all(got["can"]) and all(got["total"][t] > 0 for t in TYPES)
    assert (got["duplicates"], got["problems"]) == (1, 2)


def test_downloads_cannot_run_as_spreadsheet_formulas():
    assert _node("print(E.toCsv([['=1+1','a,b',-5]]))") == "'=1+1,\"a,b\",-5\r\n"
