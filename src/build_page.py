"""Build the live demo page, docs/index.html, from the computed summaries. MySQL is not needed.

Run from the repo root, after export_bi.py:  python src/build_page.py
The page is one self-contained file. It holds summary figures only, never invoice lines.
"""
import json
import math
from html import escape

from config import ROOT
from render import FORMATS, load_summaries, render

SUMMARY_DIR = ROOT / "outputs" / "summary"
PAGE_TEMPLATE = ROOT / "src" / "page.template.html"
PAGE = ROOT / "docs" / "index.html"

# The same steps, in the same order, as the Power BI waterfall.
WATERFALL = [("Off-tier price drift", "drift_amt"), ("Unauthorized discounts", "unauth_amt"),
             ("Excess rebates", "excess_rebate_amt"), ("Unbilled freight", "unbilled_freight_amt")]
DEFAULT_SCENARIO = "base"


def build_page(summaries: dict) -> str:
    kpis, leakage, scenarios = summaries["kpis"], summaries["leakage"], summaries["recovery"]["scenarios"]
    default_share = max(scenarios[DEFAULT_SCENARIO], key=_share)
    return render(PAGE_TEMPLATE.read_text(encoding="utf-8"), summaries | {"page": {
        "waterfall": _waterfall(kpis),
        "axis": _axis(kpis["pocket_margin"] + kpis["total_leakage_amt"]),
        "reps": _reps(leakage["by_rep"]),
        "accounts": _accounts(leakage["top_accounts"]),
        "scenario_options": _options("scenario", {name: name.capitalize() for name in scenarios}, DEFAULT_SCENARIO),
        "share_options": _options("share", {key: f"{_share(key)}%" for key in scenarios[DEFAULT_SCENARIO]},
                                  default_share),
        "recovery_data": _recovery_data(scenarios),
    }})


def _share(rate_key: str) -> int:
    return int(rate_key.removeprefix("r"))


def _bar(kind: str, left: float, width: float) -> str:
    """Positions are percentages of the chart's width."""
    return f'<i class="bar {kind}" style="left:{max(left, 0):.4f}%;width:{max(width, 0):.4f}%"></i>'


def _waterfall(kpis: dict) -> str:
    """The opening bar already allows for contract terms and approved discounts, so every falling step is leakage."""
    def millions(x):
        return f"${x / 1e6:.2f}M"

    opening = kpis["pocket_margin"] + kpis["total_leakage_amt"]
    rows, level = [("Margin with no leakage", millions(opening), "neutral", 0, opening)], opening
    for name, key in WATERFALL:
        level -= kpis[key]
        rows.append((name, "−" + millions(kpis[key]), "leak", level, kpis[key]))
    assert abs(level - kpis["pocket_margin"]) < 1, "The waterfall does not close"
    rows.append(("Pocket margin", millions(kpis["pocket_margin"]), "margin", 0, kpis["pocket_margin"]))
    return "\n".join(
        f'<li><span class="name">{name}</span><span class="amount">{amount}</span>'
        f'<span class="track">{_bar(kind, left / opening * 100, width / opening * 100)}</span></li>'
        for name, amount, kind, left, width in rows)


def _axis(largest: float) -> str:
    """Round tick marks from zero, at most five of them."""
    rough = largest / 4
    unit = 10 ** math.floor(math.log10(rough))
    step = next(m * unit for m in (1, 2, 5, 10) if m * unit >= rough)
    return "".join(f'<span style="left:{i * step / largest * 100:.4f}%">{FORMATS["usdm"](i * step).replace(".00", "")}'
                   "</span>" for i in range(int(largest // step) + 1))


def _reps(reps: list[dict]) -> str:
    money, largest = FORMATS["usdm"], max(r["amount"] for r in reps)
    return "\n".join(
        f'<li><span class="name">{escape(r["name"])}</span><span class="amount">{money(r["amount"])}</span>'
        f'<span class="detail">{money(r["unauthorized"])} <span class="word">unauthorized</span></span>'
        f'<span class="track">{_bar("leak", 0, r["unauthorized"] / largest * 100)}'
        f'{_bar("neutral", r["unauthorized"] / largest * 100, r["other"] / largest * 100)}</span></li>'
        for r in reps)


def _accounts(accounts: list[dict]) -> str:
    return "\n".join(
        f'<tr><th scope="row">{escape(a["name"])}<small>{escape(a["tier"])} · {escape(a["region"])}</small></th>'
        f'<td>{FORMATS["usdm"](a["amount"])}</td><td>{FORMATS["pct"](a["leakage_rate"])}</td></tr>'
        for a in accounts)


def _options(group: str, labels: dict[str, str], chosen: str) -> str:
    return "\n".join(f'<label><input type="radio" name="{group}" value="{value}"'
                     f'{" checked" if value == chosen else ""}><span>{label}</span></label>'
                     for value, label in labels.items())


def _recovery_data(scenarios: dict) -> str:
    """Every combination with its display text, so the page's script never calculates or formats a figure."""
    def cell(key, value):
        return {"value": value, "text": ("−" if key.endswith("loss") and value else "") + FORMATS["usdm"](value)}

    data = {scenario: {rate: {key: cell(key, value) for key, value in result.items() if key != "kept_share"}
                       for rate, result in rates.items()} for scenario, rates in scenarios.items()}
    # Indented because render() reads two closing braces in a row as a broken token.
    return json.dumps(data, indent=0, ensure_ascii=False).replace("<", "\\u003c")


def main() -> None:
    PAGE.write_text(build_page(load_summaries(SUMMARY_DIR)), encoding="utf-8", newline="\n")
    print(f"Wrote {PAGE.relative_to(ROOT).as_posix()} ({PAGE.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
