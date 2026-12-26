"""Milestone 3: how much of the leakage is worth recovering, and how far prices can safely move.

Run from the repo root, after load_mysql.py:  python src/simulator.py

Assumptions, chosen to be cautious:
  * Every recovered dollar, including rebates and freight, feels like a price increase to the customer.
  * A line's new volume = old volume x (1 + increase) ^ elasticity.
  * An account lost to churn is lost for the whole period, not from the date it leaves.
Amounts cover the whole period in the data.
"""
import numpy as np
import pandas as pd

from churn import ChurnModel, build_panel, fit_churn
from elasticity_model import estimate_elasticity, load_lines
from db import get_connection

RATES = [0.25, 0.50, 0.75, 1.00]
# scenario: (which elasticity to use, which percentile of the churn range)
SCENARIOS = {"pessimistic": ("ci_low", 90), "base": ("elasticity", 50), "optimistic": ("ci_high", 10)}
PRICE_STEPS = np.round(np.arange(0, 0.1001, 0.005), 3)
MAX_ADDED_CHURN = 0.02
# More cautious than the pessimistic scenario (90): few accounts left, so the churn estimate is weak.
GUARDRAIL_CHURN_PERCENTILE = 97.5
MIN_POCKET_MARGIN = 0.15
DISCOUNT_STEP = 0.005


def simulate(lines: pd.DataFrame, elasticity: pd.DataFrame, churn: ChurnModel, recovery_rates) -> pd.DataFrame:
    """Net recoverable margin per scenario, recovery rate, tier and category."""
    e = elasticity.set_index("category")
    leak, margin = lines.total_leakage_amt, lines.pocket_margin
    by_account = lines.groupby("customer_id")[["total_leakage_amt", "net_amount"]].sum()
    account_leak_pct = (by_account.total_leakage_amt / by_account.net_amount).clip(lower=0)
    frames = []
    for scenario, (column, percentile) in SCENARIOS.items():
        line_elasticity = lines.category.map(e[column])
        for rate in recovery_rates:
            increase = (rate * leak / lines.net_amount).clip(lower=0)
            new_margin = margin + rate * leak
            kept = new_margin * (1 + increase) ** line_elasticity
            lost_share = pd.Series(churn.added_churn(rate * account_leak_pct.to_numpy(), percentile),
                                   index=account_leak_pct.index)
            frames.append(pd.DataFrame({
                "scenario": scenario, "tier": lines.tier, "category": lines.category, "recovery_rate": rate,
                "gross_recovered": rate * leak,
                "volume_loss": new_margin - kept,
                "churn_loss": kept * lines.customer_id.map(lost_share),
            }).groupby(["scenario", "tier", "category", "recovery_rate"], as_index=False).sum())
    result = pd.concat(frames, ignore_index=True)
    result["net_recoverable"] = result.gross_recovered - result.volume_loss - result.churn_loss
    return result


def guardrails(lines: pd.DataFrame, elasticity: pd.DataFrame, churn: ChurnModel) -> pd.DataFrame:
    """Per tier and category: the largest safe price increase and the largest safe discretionary discount.

    Price increase: with pessimistic elasticity and churn at GUARDRAIL_CHURN_PERCENTILE, margin does not
    fall and added churn stays within the limit.
    Discount: average pocket margin stays at or above the floor when prices follow the contract.
    """
    low = elasticity.set_index("category").ci_low
    cautious_churn = churn.added_churn(PRICE_STEPS, GUARDRAIL_CHURN_PERCENTILE)
    churn_ok = cautious_churn <= MAX_ADDED_CHURN
    cells = lines.groupby(["tier", "category"]).agg(
        contract=("contract_revenue", "sum"), net=("net_amount", "sum"), rebate=("contract_rebate_amt", "sum"),
        freight=("absorbed_freight_amt", "sum"), cost=("cost_of_goods", "sum"), margin=("pocket_margin", "sum"),
        rebate_pct=("contract_rebate_pct", "first")).reset_index()
    rows = []
    for c in cells.itertuples():
        # A higher price also earns the customer a slightly larger contract rebate.
        volume_only = (c.margin + PRICE_STEPS * (c.net - c.rebate)) * (1 + PRICE_STEPS) ** low[c.category]
        safe = _last_safe_step(churn_ok & (volume_only * (1 - cautious_churn) >= c.margin))
        churn_limit = _last_safe_step(churn_ok)
        floor_revenue = c.cost / (1 - MIN_POCKET_MARGIN)
        max_discount = 1 - (floor_revenue + c.freight) / (c.contract * (1 - c.rebate_pct))
        rows.append({
            "tier": c.tier, "category": c.category,
            "max_safe_price_increase_pct": safe,
            "limited_by": "none (10% cap)" if safe == PRICE_STEPS[-1] else "churn" if safe == churn_limit else "margin",
            "margin_only_limit_pct": _last_safe_step(volume_only >= c.margin),
            "max_safe_discount_pct": max(0.0, np.floor(max_discount / DISCOUNT_STEP + 1e-9) * DISCOUNT_STEP),
        })
    return pd.DataFrame(rows)


def churn_price_limits(churn: ChurnModel, percentiles) -> pd.DataFrame:
    """Largest price increase that keeps added churn within the limit, by how cautious a view is taken."""
    return pd.DataFrame({"percentile": percentiles, "max_price_increase": [
        _last_safe_step(churn.added_churn(PRICE_STEPS, q) <= MAX_ADDED_CHURN) for q in percentiles]})


def _last_safe_step(ok: np.ndarray) -> float:
    """Largest step for which it and every smaller step are safe. Step 0 changes nothing, so it always is."""
    unsafe = np.flatnonzero(~ok[1:])
    return float(PRICE_STEPS[unsafe[0] if len(unsafe) else -1])


def main() -> None:
    conn = get_connection()
    lines = load_lines(conn)
    conn.close()
    elasticity = estimate_elasticity(lines)
    churn = fit_churn(build_panel(lines))
    sim = simulate(lines, elasticity, churn, RATES)
    guard = guardrails(lines, elasticity, churn)

    def show(title, df, money=(), pct=(), number=()):
        fmt = ({c: "{:,.0f}".format for c in money} | {c: "{:.1%}".format for c in pct}
               | {c: "{:.2f}".format for c in number})
        print(f"\n{title}\n{df.to_string(index=False, formatters=fmt)}")

    show("PRICE ELASTICITY BY CATEGORY (95% confidence interval)", elasticity,
         number=["elasticity", "ci_low", "ci_high"])

    curve = pd.DataFrame({"price_increase": [0.01, 0.02, 0.03, 0.05, 0.10]})
    for name, q in (("p10", 10), ("median", 50), ("p90", 90), ("p97.5", 97.5)):
        curve[name] = churn.added_churn(curve.price_increase.to_numpy(), q)
    show(f"ADDED CHURN AFTER A PRICE INCREASE ({churn.events} of {churn.accounts} accounts left; "
         f"range from {len(churn.draws):,} resamples)", curve, pct=curve.columns)

    slope_low, slope_high = np.percentile(churn.draws[:, 1], [2.5, 97.5])
    print(f"Price effect on churn, 95% range: {slope_low:.1f} to {slope_high:.1f} log-odds per log point. "
          + ("It includes zero: this data alone does not prove that price increases cause churn, or that they do not."
             if slope_low < 0 < slope_high else "It excludes zero."))
    show(f"PRICE INCREASE THAT KEEPS ADDED CHURN WITHIN {MAX_ADDED_CHURN:.0%} (steps of 0.5%, capped at 10%)",
         churn_price_limits(churn, [50, 90, 97.5]), pct=["max_price_increase"])

    money = ["gross_recovered", "volume_loss", "churn_loss", "net_recoverable"]
    totals = sim.groupby(["scenario", "recovery_rate"])[money].sum().reset_index()
    totals["order"] = totals.scenario.map(list(SCENARIOS).index)
    totals = totals.sort_values(["recovery_rate", "order"]).drop(columns="order")
    totals["net_per_year"] = totals.net_recoverable / (lines.yr_month.nunique() / 12)
    totals["kept"] = totals.net_recoverable / totals.gross_recovered
    show(f"NET RECOVERABLE MARGIN, {lines.yr_month.nunique()} months", totals, money=[*money, "net_per_year"], pct=["recovery_rate", "kept"])

    full = sim[(sim.scenario == "base") & (sim.recovery_rate == 1)]
    show("BASE CASE AT 100% RECOVERY, BY TIER", full.groupby("tier")[money].sum().reset_index(), money=money)
    show(f"GUARDRAILS (price increase: churn at percentile {GUARDRAIL_CHURN_PERCENTILE}; discount: {MIN_POCKET_MARGIN:.0%} pocket margin floor)", guard,
         pct=["max_safe_price_increase_pct", "margin_only_limit_pct", "max_safe_discount_pct"])


if __name__ == "__main__":
    main()
