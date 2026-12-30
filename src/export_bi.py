"""Milestone 4: export BI-ready CSVs, JSON summaries, charts, the KPI specification and the README.

Run from the repo root, after load_mysql.py:  python src/export_bi.py
Everything is read from the SQL views and the Milestone 3 models. Nothing is recalculated here
beyond shares and counts.
"""
import json
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

from churn import build_panel, fit_churn
from config import ROOT
from db import get_connection, query
from elasticity_model import estimate_elasticity, load_lines
from load_mysql import DataQualityError, run_dq_checks
from render import SUMMARIES, load_summaries, render
from simulator import (GUARDRAIL_CHURN_PERCENTILE, MAX_ADDED_CHURN, MIN_POCKET_MARGIN, RATES, SCENARIOS, guardrails,
                       simulate)

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402  (the backend must be set first)

PROCESSED_DIR = ROOT / "data" / "processed"
OUTPUTS_DIR = ROOT / "outputs"
SPEC_TEMPLATE = ROOT / "docs" / "KPI_SPEC.template.md"
SPEC = ROOT / "docs" / "KPI_SPEC.md"
README_TEMPLATE = ROOT / "docs" / "README.template.md"
README = ROOT / "README.md"

# Customer, product and rep attributes are left to the dimension tables.
FACT_COLUMNS = """invoice_line_key, invoice_no, line_no, invoice_date_key, rebate_date_key, customer_key, product_key,
    rep_key, quantity, is_return, list_price, contract_price, invoiced_unit_price, discount_pct, discount_source,
    approval_code, is_breach, freight_known, list_revenue, tier_discount_amt, contract_revenue, drift_amt,
    gross_invoiced, authorized_disc_amt, unauth_amt, net_amount, contract_rebate_amt, excess_rebate_amt,
    absorbed_freight_amt, unbilled_freight_amt, total_leakage_amt, pocket_revenue, cost_of_goods, pocket_margin"""
TABLES = {
    "fact_line_economics": f"SELECT {FACT_COLUMNS} FROM vw_line_economics ORDER BY invoice_line_key",
    "dim_customer": "SELECT * FROM dim_customer ORDER BY customer_key",
    "dim_product": "SELECT * FROM dim_product ORDER BY product_key",
    "dim_rep": "SELECT * FROM dim_rep ORDER BY rep_key",
    "dim_date": "SELECT * FROM dim_date ORDER BY date_key",
    "margin_waterfall": "SELECT * FROM vw_margin_waterfall ORDER BY yr_month, tier, region, step_no",
    "discount_variance": "SELECT * FROM vw_discount_variance ORDER BY rep_key, tier",
}
STEADY = 0.0005          # a change in the leakage rate below 0.05 percentage points is not called a trend
LEAK_TYPES = {"unauth_amt": ("unauthorized_discount", "Unauthorized discounts"),
              "unbilled_freight_amt": ("unbilled_freight", "Unbilled freight"),
              "drift_amt": ("price_drift", "Off-tier price drift"),
              "excess_rebate_amt": ("excess_rebate", "Excess rebates")}


def export_all(conn, processed_dir: Path, outputs_dir: Path, spec_path: Path) -> dict:
    """Write every file and return the four summaries."""
    checks = pd.concat([run_dq_checks(conn, stage, record=False) for stage in ("staging", "fact")])
    lines = load_lines(conn)
    elasticity = estimate_elasticity(lines)
    churn = fit_churn(build_panel(lines))
    sim, guard = simulate(lines, elasticity, churn, RATES), guardrails(lines, elasticity, churn)

    tables = {name: query(conn, sql) for name, sql in TABLES.items()}
    money = ["gross_recovered", "volume_loss", "churn_loss", "net_recoverable"]
    tables["recovery_scenarios"] = sim.round({c: 2 for c in money})
    tables["guardrails"] = guard
    processed_dir.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        _write_csv(df, processed_dir / f"{name}.csv")

    summaries = {
        "kpis": _kpis(conn, lines),
        "leakage": _leakage(conn),
        "recovery": _recovery(lines, elasticity, churn, sim, guard, tables["dim_rep"]),
        "data_quality": _data_quality(conn, checks),
    }
    summary_dir, chart_dir = outputs_dir / "summary", outputs_dir / "charts"
    for folder in (summary_dir, chart_dir, spec_path.parent):
        folder.mkdir(parents=True, exist_ok=True)
    for name in SUMMARIES:
        text = json.dumps(summaries[name], indent=2, ensure_ascii=False)
        (summary_dir / f"{name}.json").write_text(text + "\n", encoding="utf-8", newline="\n")
    web_dir = outputs_dir / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    (web_dir / "explorer.json").write_text(_explorer(conn), encoding="utf-8", newline="\n")
    _draw_waterfall(tables["margin_waterfall"], chart_dir / "waterfall.png")
    _draw_reps(conn, chart_dir / "leakage_by_rep.png")
    _draw_recovery(sim, chart_dir / "recovery_scenarios.png")
    spec_path.write_text(render(SPEC_TEMPLATE.read_text(encoding="utf-8"), load_summaries(summary_dir)),
                         encoding="utf-8", newline="\n")
    return summaries


def _write_csv(df: pd.DataFrame, path: Path) -> None:
    df = df.copy()
    if "rebate_date_key" in df:
        df["rebate_date_key"] = df.rebate_date_key.astype("Int64")       # keep integer keys next to NULLs
    df.to_csv(path, index=False, encoding="utf-8", lineterminator="\n", na_rep="")


# ---------- Summaries ----------

def _kpis(conn, lines) -> dict:
    row = query(conn, "SELECT * FROM vw_leakage_kpis").iloc[0]
    kpis = {name: int(value) if name == "invoice_lines" else float(value) for name, value in row.items()}
    first, last = lines.invoice_date.min(), lines.invoice_date.max()
    return kpis | {"accounts": int(lines.customer_id.nunique()), "months": int(lines.yr_month.nunique()),
                   "first_month": first.strftime("%B %Y"), "last_month": last.strftime("%B %Y")}


def _leakage(conn) -> dict:
    df = query(conn, f"""SELECT customer_id, rep_id, tier, is_return, yr_month, contract_revenue, total_leakage_amt,
                                {', '.join(LEAK_TYPES)} FROM vw_line_economics""")
    amounts = ["contract_revenue", "total_leakage_amt", *LEAK_TYPES]
    df[amounts] = df[amounts].astype(float)
    total = df.total_leakage_amt.sum()
    by_type = {}
    for column, (key, name) in LEAK_TYPES.items():
        hit = df[(df[column] != 0) & (df.is_return == 0)]
        by_type[key] = {"name": name, "amount": _money(df[column].sum()), "share": _ratio(df[column].sum() / total),
                        "sales_lines": len(hit), "accounts": int(hit.customer_id.nunique())}
    tiers = df.groupby("tier")[["total_leakage_amt", "contract_revenue"]].sum()
    accounts = query(conn, "SELECT * FROM vw_leakage_by_account WHERE leakage_rank <= 10 ORDER BY leakage_rank")
    reps = _reps(conn)
    top_unauth = reps.nlargest(len(reps) // 4, "unauth_amt")          # the top quarter of the team
    return {
        "by_type": by_type,
        "ranked": sorted(by_type.values(), key=lambda t: -t["amount"]),
        "by_tier": {tier: {"amount": _money(r.total_leakage_amt),
                           "rate": _ratio(r.total_leakage_amt / r.contract_revenue)} for tier, r in tiers.iterrows()},
        "trend": _trend(df, query(conn, "SELECT yr_month, period FROM vw_compare_months")),
        "top_accounts_count": len(accounts),
        "top_accounts": [{"customer_id": a.customer_id, "name": a.customer_name, "tier": a.tier, "region": a.region,
                          "amount": _money(a.total_leakage_amt), "leakage_rate": _ratio(a.leakage_rate)}
                         for a in accounts.itertuples()],
        "top_unauthorized_reps": {
            "count": len(top_unauth), "total_reps": len(reps),
            "share": _ratio(top_unauth.unauth_amt.sum() / reps.unauth_amt.sum()),
            "amount": _money(top_unauth.unauth_amt.sum()), "names": ", ".join(top_unauth.rep_name),
            "reps": [{"rep_id": r.rep_id, "name": r.rep_name, "limit": float(r.max_discount_pct),
                      "amount": _money(r.unauth_amt), "breach_rate": _ratio(r.breach_rate)}
                     for r in top_unauth.itertuples()]},
        "by_rep": [{"rep_id": r.rep_id, "name": r.rep_name, "amount": _money(r.total),
                    "unauthorized": _money(r.unauth_amt), "other": _money(r.total - r.unauth_amt)}
                   for r in reps.sort_values("total", ascending=False).itertuples()],
    }


def _trend(df: pd.DataFrame, months: pd.DataFrame) -> dict:
    """The latest period against the one before it, with the words the README needs."""
    if months.empty:
        raise SystemExit("At least two months of invoices are needed to show a trend.")
    sums = df.merge(months, on="yr_month").groupby("period")[["contract_revenue", "total_leakage_amt", *LEAK_TYPES]].sum()
    rate = sums.total_leakage_amt / sums.contract_revenue
    change = rate["latest"] - rate["previous"]
    types = sums[list(LEAK_TYPES)]
    driver = (types.loc["latest"] - types.loc["previous"]).abs().idxmax()
    end = months.groupby("period").yr_month.max()
    result = {"direction": "steady" if abs(change) < STEADY else "rising" if change > 0 else "falling",
              "months": int((months.period == "latest").sum()), "driver": LEAK_TYPES[driver][1].lower()}
    for period in ("previous", "latest"):
        result |= {f"{period}_end": pd.Timestamp(end[period] + "-01").strftime("%B %Y"),
                   f"{period}_rate": _ratio(rate[period]), f"{period}_driver_amount": _money(types.loc[period, driver])}
    return result


def _reps(conn) -> pd.DataFrame:
    reps = query(conn, """SELECT rep_id, rep_name, max_discount_pct, SUM(unauth_amt) AS unauth_amt,
                                 SUM(total_leakage_amt) AS total,
                                 SUM(is_return = 0 AND is_breach) * 1.000000
                                     / SUM(is_return = 0 AND discount_pct > 0) AS breach_rate
                          FROM vw_line_economics GROUP BY rep_id, rep_name, max_discount_pct""")
    numeric = ["max_discount_pct", "unauth_amt", "total", "breach_rate"]
    reps[numeric] = reps[numeric].astype(float)
    return reps


def _recovery(lines, elasticity, churn, sim, guard, reps) -> dict:
    years = lines.yr_month.nunique() / 12
    totals = sim.groupby(["scenario", "recovery_rate"])[["gross_recovered", "volume_loss", "churn_loss",
                                                         "net_recoverable"]].sum()
    scenarios = {name: {f"r{rate:.0%}".rstrip("%"): {
        "gross": _money(t.gross_recovered), "volume_loss": _money(t.volume_loss), "churn_loss": _money(t.churn_loss),
        "net": _money(t.net_recoverable), "net_per_year": _money(t.net_recoverable / years),
        "kept_share": _ratio(t.net_recoverable / t.gross_recovered)}
        for rate, t in totals.loc[name].iterrows()} for name in SCENARIOS}

    limit = float(guard.max_safe_price_increase_pct.min())
    by_account = lines.groupby("customer_id")[["total_leakage_amt", "net_amount"]].sum()
    above_limit = by_account.total_leakage_amt / by_account.net_amount > limit
    median, cautious = (churn.added_churn(limit, q) for q in (50, GUARDRAIL_CHURN_PERCENTILE))
    low, high = np.percentile(churn.draws[:, 1], [2.5, 97.5])
    tightest = guard.loc[guard.max_safe_discount_pct.idxmin()]
    rep_limits = reps.max_discount_pct.astype(float)
    return {
        "scenarios": scenarios,
        "guardrail": {
            "max_price_increase": limit, "accounts_above_limit_at_full_recovery": int(above_limit.sum()),
            "churn_percentile": GUARDRAIL_CHURN_PERCENTILE,
            "max_added_churn": MAX_ADDED_CHURN, "added_churn_median": _ratio(median),
            "added_churn_cautious": _ratio(cautious), "margin_floor": MIN_POCKET_MARGIN,
            "tightest_discount": {"tier": tightest.tier, "category": tightest.category,
                                  "limit": round(float(tightest.max_safe_discount_pct), 4)},
            "lowest_rep_limit": float(rep_limits.min()), "highest_rep_limit": float(rep_limits.max()),
            "cells": len(guard),
            "cells_below_highest_rep_limit": int((guard.max_safe_discount_pct < rep_limits.max()).sum()),
            "discount_limits": [{"tier": g.tier, "category": g.category, "limit": round(g.max_safe_discount_pct, 4)}
                                for g in guard.itertuples()]},
        "churn": {"accounts_lost": churn.events, "accounts": int(churn.accounts),
                  "effect_low": round(float(low), 2), "effect_high": round(float(high), 2),
                  "evidence": "too weak to prove or rule out a link between price increases and lost accounts"
                              if low < 0 < high else "consistent with price increases causing lost accounts"},
        "elasticity": [{"category": e.category, "estimate": round(e.elasticity, 4), "ci_low": round(e.ci_low, 4),
                        "ci_high": round(e.ci_high, 4)} for e in elasticity.itertuples()],
    }


def _data_quality(conn, checks) -> dict:
    found = checks.set_index("check_name").failed_rows
    blocking = checks[checks.severity == "ERROR"]
    # Counted on the loaded lines. The staging checks also count the duplicate copies.
    loaded = query(conn, """SELECT COUNT(*) AS n, SUM(discount_source = 'DERIVED') AS derived,
                                   SUM(freight_billed IS NULL) AS no_freight, SUM(is_return) AS returned
                            FROM fact_invoices""").iloc[0]
    converted = query(conn, r"""SELECT SUM(invoice_date NOT REGEXP '^[0-9]{4}-[0-9]{2}-[0-9]{2}$') FROM (
                                    SELECT invoice_date, ROW_NUMBER() OVER (PARTITION BY invoice_no, line_no
                                                                            ORDER BY load_id) AS copy_no
                                    FROM stg_invoices) s WHERE copy_no = 1""").iloc[0, 0]
    unknown = query(conn, """SELECT COUNT(*), SUM(f.freight_cost) FROM vw_line_economics v
                             JOIN fact_invoices f USING (invoice_line_key)
                             WHERE v.freight_terms = 'PREPAID_ADD' AND v.freight_known = 0""").iloc[0]
    return {
        "raw_rows": int(query(conn, "SELECT COUNT(*) FROM stg_invoices").iloc[0, 0]),
        "loaded_lines": int(loaded.n),
        "duplicate_rows_removed": int(found["duplicate_rows"]),
        "dates_converted": int(converted), "discounts_recalculated": int(loaded.derived),
        "freight_unknown": int(loaded.no_freight), "returns_loaded": int(loaded.returned),
        "blocking_checks": len(blocking), "blocking_checks_passed": int((blocking.status == "PASS").sum()),
        "warnings": int((checks.status == "WARN").sum()),
        "unknown_freight_lines": int(unknown.iloc[0]), "unknown_freight_cost": _money(unknown.iloc[1]),
    }


def _explorer(conn) -> str:
    """Totals per account, category and quarter, in whole dollars: what the live page filters. No invoice lines."""
    df = query(conn, """SELECT customer_id, customer_name, tier, region, rep_id, rep_name, category,
                               CONCAT(LEFT(yr_month, 4), '-Q', CEIL(RIGHT(yr_month, 2) / 3)) AS quarter,
                               SUM(contract_revenue) AS contract, SUM(drift_amt) AS drift, SUM(unauth_amt) AS unauth,
                               SUM(excess_rebate_amt) AS rebate, SUM(unbilled_freight_amt) AS freight,
                               SUM(pocket_revenue) AS revenue, SUM(pocket_margin) AS margin
                        FROM vw_line_economics
                        GROUP BY customer_id, customer_name, tier, region, rep_id, rep_name, category, quarter
                        ORDER BY customer_id, rep_id, category, quarter""")
    accounts = df[["customer_id", "customer_name", "tier", "region"]].drop_duplicates()
    reps = df[["rep_id", "rep_name"]].drop_duplicates().sort_values("rep_id")
    lists = {"accounts": [dict(zip(("id", "name", "tier", "region"), a)) for a in accounts.itertuples(index=False)],
             "reps": reps.rep_name.tolist(), "categories": sorted(df.category.unique()),
             "periods": sorted(df.quarter.unique())}
    keys = [df.customer_id.map({c: i for i, c in enumerate(accounts.customer_id)}),
            df.rep_id.map({r: i for i, r in enumerate(reps.rep_id)}),
            df.category.map({c: i for i, c in enumerate(lists["categories"])}),
            df.quarter.map({q: i for i, q in enumerate(lists["periods"])})]
    money = [df[m].astype(float).round().astype(int)
             for m in ("contract", "drift", "unauth", "rebate", "freight", "revenue", "margin")]
    lists["cells"] = [[int(v) for v in row] for row in zip(*keys, *money)]
    # One entry per line, so that a change is easy to see in git.
    return "{\n" + ",\n".join(f'"{name}": [\n' + ",\n".join(
        json.dumps(entry, ensure_ascii=False, separators=(",", ":")) for entry in entries) + "\n]"
        for name, entries in lists.items()) + "\n}\n"


def _money(x) -> float:
    return round(float(x), 2)


def _ratio(x) -> float:
    return round(float(x), 6)


# ---------- Charts ----------

SURFACE, INK, MUTED, GRID = "#ffffff", "#191919", "#666666", "#e4e4e4"
BLUE, ORANGE, NEUTRAL = "#257de0", "#f47230", "#b8b8b8"
plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Segoe UI", "Arial", "DejaVu Sans"],
                     "font.size": 10, "text.color": INK, "axes.labelcolor": MUTED, "xtick.color": MUTED,
                     "ytick.color": INK, "axes.edgecolor": GRID, "figure.facecolor": SURFACE,
                     "axes.facecolor": SURFACE})


def _figure(title: str, subtitle: str, height: float):
    fig, ax = plt.subplots(figsize=(9, height))
    fig.subplots_adjust(left=0.23, right=0.93, top=1 - 0.95 / height, bottom=0.6 / height)
    fig.text(0.03, 1 - 0.34 / height, title, fontsize=14, fontweight="semibold")
    fig.text(0.03, 1 - 0.62 / height, subtitle, fontsize=10, color=MUTED)
    ax.spines[["top", "right", "left", "bottom"]].set_visible(False)
    ax.tick_params(length=0)
    ax.set_axisbelow(True)
    return fig, ax


def _save(fig, path: Path) -> None:
    fig.savefig(path, dpi=160, metadata={"Software": None})
    plt.close(fig)


def _draw_waterfall(waterfall: pd.DataFrame, path: Path) -> None:
    """Starts at contract margin: on a list-revenue scale the leakage bars would be too thin to see."""
    steps = waterfall.assign(amount=waterfall.amount.astype(float)).groupby(["step_no", "step_name", "step_type"],
                                                                            as_index=False).amount.sum()
    amount = steps.set_index("step_name").amount
    start = amount["Contract revenue"] + amount["Cost of goods"]
    middle = steps[(steps.step_no > 3) & steps.step_type.isin(["LEAKAGE", "CONTRACTUAL"])]
    fig, ax = _figure("From contract margin to pocket margin",
                      "USD millions, full period. Contract margin = contract revenue less cost of goods.", 5.4)
    level, rows = start, [("Contract margin", 0, start, NEUTRAL)]
    for s in middle.itertuples():
        rows.append((s.step_name, level + s.amount, -s.amount, ORANGE if s.step_type == "LEAKAGE" else BLUE))
        level += s.amount
    rows.append(("Pocket margin", 0, amount["Pocket margin"], NEUTRAL))
    assert abs(level - amount["Pocket margin"]) < 1, "The waterfall chart does not close"
    for i, (_, left, width, color) in enumerate(rows):
        ax.barh(i, width / 1e6, left=left / 1e6, color=color, height=0.56)
        sign = "" if color == NEUTRAL else "−"
        ax.text((left + width) / 1e6 + 0.6, i, f"{sign}${width / 1e6:.2f}M", va="center", color=INK)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.invert_yaxis()
    ax.set_xlim(0, start / 1e6 * 1.12)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.xaxis.set_major_formatter(lambda x, _: f"${x:.0f}M")
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (NEUTRAL, BLUE, ORANGE)]
    ax.legend(handles, ["Margin", "Allowed by contract or policy", "Leakage"], loc="lower left", frameon=True,
              facecolor=SURFACE, edgecolor=SURFACE, framealpha=1, bbox_to_anchor=(0.01, 0.12))
    _save(fig, path)


def _draw_reps(conn, path: Path) -> None:
    reps = _reps(conn).sort_values("total", ascending=False, ignore_index=True)
    fig, ax = _figure("Leakage by sales rep", "USD thousands, full period, net of returns.", 6.4)
    unauth, other = reps.unauth_amt / 1e3, (reps.total - reps.unauth_amt) / 1e3
    ax.barh(reps.index, unauth, color=ORANGE, height=0.6, edgecolor=SURFACE, linewidth=1.5,
            label="Unauthorized discounts")
    ax.barh(reps.index, other, left=unauth, color=NEUTRAL, height=0.6, edgecolor=SURFACE, linewidth=1.5,
            label="All other leakage")
    for i, total in enumerate(reps.total / 1e3):
        ax.text(total + 6, i, f"${total:,.0f}K", va="center")
    ax.set_yticks(reps.index, reps.rep_name + "  " + reps.rep_id)
    ax.invert_yaxis()
    ax.set_xlim(0, reps.total.max() / 1e3 * 1.12)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.xaxis.set_major_formatter(lambda x, _: f"${x:,.0f}K")
    ax.legend(loc="lower right", frameon=True, facecolor=SURFACE, edgecolor=SURFACE, framealpha=1)
    _save(fig, path)


def _draw_recovery(sim: pd.DataFrame, path: Path) -> None:
    net = sim.groupby(["recovery_rate", "scenario"]).net_recoverable.sum().unstack() / 1e6
    gross = sim[sim.scenario == "base"].groupby("recovery_rate").gross_recovered.sum() / 1e6
    zero = pd.DataFrame(0.0, index=[0.0], columns=net.columns)
    net, gross = pd.concat([zero, net]), pd.concat([pd.Series({0.0: 0.0}), gross])
    fig, ax = _figure("Margin gained as more leakage is recovered",
                      "USD millions, full period, by share of leakage recovered.", 4.8)
    fig.subplots_adjust(left=0.08, right=0.74)
    ax.fill_between(net.index, net.pessimistic, net.optimistic, color=BLUE, alpha=0.12, linewidth=0)
    ax.plot(gross.index, gross, color=NEUTRAL, linewidth=2)
    ax.plot(net.index, net.base, color=BLUE, linewidth=2)
    ax.plot(1, net.base[1.0], "o", color=BLUE, markersize=9, markeredgecolor=SURFACE, markeredgewidth=2)
    ax.text(1.03, gross[1.0], f"Leakage recovered  ${gross[1.0]:.2f}M", va="center")
    ax.text(1.03, net.base[1.0], f"Net gain, base case  \\${net.base[1.0]:.2f}M\n"
                                 f"(range \\${net.pessimistic[1.0]:.2f}M to \\${net.optimistic[1.0]:.2f}M)",
            va="center", linespacing=1.4)
    ax.set_xlim(0, 1.02)
    ax.set_ylim(0, gross[1.0] * 1.08)
    ax.set_xticks([0, 0.25, 0.5, 0.75, 1], ["0%", "25%", "50%", "75%", "100%"])
    ax.tick_params(axis="y", colors=MUTED)
    ax.tick_params(axis="x", pad=8)
    ax.yaxis.set_major_formatter(lambda y, _: f"${y:.0f}M")
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    _save(fig, path)


def main() -> None:
    conn = get_connection()
    try:
        summaries = export_all(conn, PROCESSED_DIR, OUTPUTS_DIR, SPEC)
    except DataQualityError as err:
        raise SystemExit(f"{err}\nNothing was exported. Fix the data and rerun load_mysql.py.") from None
    conn.close()
    README.write_text(render(README_TEMPLATE.read_text(encoding="utf-8"), load_summaries(OUTPUTS_DIR / "summary")),
                      encoding="utf-8", newline="\n")
    print("FILES WRITTEN")
    files = [*sorted(PROCESSED_DIR.glob("*.csv")), *sorted((OUTPUTS_DIR / "summary").glob("*.json")),
             *sorted((OUTPUTS_DIR / "charts").glob("*.png")), SPEC, README]
    for path in files:
        rows = f"{len(pd.read_csv(path, usecols=[0])):>8,} rows" if path.suffix == ".csv" else ""
        print(f"  {path.relative_to(ROOT).as_posix():<44}{path.stat().st_size / 1024:>9,.0f} KB {rows}")
    kpis, base = summaries["kpis"], summaries["recovery"]["scenarios"]["base"]["r100"]
    print(f"\nTotal leakage ${kpis['total_leakage_amt']:,.2f}   "
          f"Net recoverable, base case ${base['net']:,.2f}")


if __name__ == "__main__":
    main()
