"""Build clean sales and return lines with pricing leakage, plus the answer key.

The answer key (labels) records exactly how much was leaked on each line. It is
used only to test the SQL later and is never loaded into MySQL.
"""
import numpy as np
import pandas as pd

from config import CFG, LEAK_COLS

KEY = ["invoice_no", "line_no"]
INVOICE_COLS = [
    "invoice_no", "line_no", "invoice_date", "customer_id", "sku", "rep_id", "quantity",
    "list_price", "unit_cost", "invoiced_unit_price", "discount_pct", "approval_code",
    "net_amount", "freight_cost", "freight_billed", "rebate_amount", "rebate_posted_date",
]
_NEXT_TIER = {"Silver": "Gold", "Gold": "Platinum"}


def build_invoices(customers: pd.DataFrame, products: pd.DataFrame, reps: pd.DataFrame,
                   rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (invoice lines in raw column order, leakage labels per line)."""
    df = _order_panel(customers, products, reps, rng)
    df = _add_prices(df, customers, products, rng)
    df = _add_discounts(df, reps, rng)
    df = _remove_churned(df, rng)
    df = _add_quantities(df, rng)
    df = _add_freight_and_rebates(df, rng)
    df = _number_invoices(df)
    df = pd.concat([df, _build_returns(df, rng)], ignore_index=True)
    df = df.sort_values(["invoice_date", *KEY], ignore_index=True)
    return df[INVOICE_COLS], df[KEY + LEAK_COLS]


def _order_panel(customers, products, reps, rng) -> pd.DataFrame:
    """One row per account, SKU and month in which the account buys that SKU."""
    months = pd.period_range(CFG.start, CFG.end, freq="M")
    rep_pool = {region: list(rng.permutation(g.rep_id)) for region, g in reps.groupby("region")}
    frames = []
    for i, c in enumerate(customers.itertuples()):
        lo, hi = CFG.skus_per_account
        skus = rng.choice(products.sku, rng.integers(lo, hi + 1), replace=False)
        pool = rep_pool[c.region]
        pool.append(pool.pop(0))                       # share accounts evenly between reps
        # Each account places three orders a month, on business days.
        order_dates = np.array([rng.choice(pd.bdate_range(m.start_time, m.end_time.normalize()), 3, replace=False)
                                for m in months])
        grid = pd.DataFrame({
            "customer_id": c.customer_id,
            "rep_id": pool[-1],
            "sku": np.repeat(skus, len(months)),
            "month_no": np.tile(np.arange(len(months)), len(skus)),
        })
        grid["pair_scale"] = np.repeat(rng.lognormal(0, 0.5, len(skus)), len(months))
        grid["invoice_date"] = order_dates[grid.month_no, rng.integers(0, 3, len(grid))]
        frames.append(grid[rng.random(len(grid)) < CFG.monthly_buy_rate])
    return pd.concat(frames, ignore_index=True)


def _add_prices(df, customers, products, rng) -> pd.DataFrame:
    """List price and cost on the invoice date, and the unit price actually invoiced."""
    p = products.copy()
    p["list_2024"] = (p.current_list_price / (1 + rng.uniform(0.02, 0.06, len(p)))).round(2)
    p["cost_2024"] = (p.current_unit_cost / (1 + rng.uniform(0.01, 0.04, len(p)))).round(2)

    c = customers.copy()
    c["drift_from"] = np.inf
    eligible = c.index[c.tier.isin(list(_NEXT_TIER))]
    drifted = rng.choice(eligible, CFG.drift_accounts, replace=False)
    lo, hi = CFG.drift_start_month
    c.loc[drifted, "drift_from"] = rng.integers(lo, hi + 1, CFG.drift_accounts)
    c["drift_discount"] = c.tier.map(lambda t: CFG.tiers[_NEXT_TIER.get(t, t)].discount_pct)

    df = df.merge(p, on="sku").merge(c, on="customer_id")
    new_prices = df.invoice_date >= pd.Timestamp(CFG.price_increase_date)
    df["list_price"] = np.where(new_prices, df.current_list_price, df.list_2024)
    df["unit_cost"] = np.where(new_prices, df.current_unit_cost, df.cost_2024)
    df["contract_price"] = (df.list_price * (1 - df.contract_discount_pct)).round(2)
    drift_price = (df.list_price * (1 - df.drift_discount)).round(2)
    df["invoiced_unit_price"] = np.where(df.month_no >= df.drift_from, drift_price, df.contract_price)
    return df


def _add_discounts(df, reps, rng) -> pd.DataFrame:
    """Discretionary discounts. Set independently of order size, so elasticity stays unbiased."""
    n = len(df)
    limit = df.rep_id.map(reps.set_index("rep_id").max_discount_pct)
    field_reps = reps.rep_id[reps.rep_level != "Manager"]
    offender = df.rep_id.isin(rng.choice(field_reps, CFG.offender_reps, replace=False))

    share = CFG.offender_share_of_breaches
    p_breach = np.where(offender,
                        CFG.unauthorized_share * share / offender.mean(),
                        CFG.unauthorized_share * (1 - share) / (~offender).mean())
    breach = rng.random(n) < p_breach
    p_authorized = (CFG.discounted_share - CFG.unauthorized_share) / (1 - CFG.unauthorized_share)
    authorized = ~breach & (rng.random(n) < p_authorized)
    approved = authorized & (rng.random(n) < CFG.approved_over_limit_share)

    within = rng.uniform(0.01, limit)
    above = limit + rng.uniform(0.01, 0.05, n)
    unapproved = limit + np.where(offender, rng.uniform(0.04, 0.12, n), rng.uniform(0.02, 0.10, n))
    pct = np.select([breach, approved, authorized], [unapproved, above, within], 0.0)
    df["discount_pct"] = (np.round(pct / 0.005) * 0.005).round(4)      # reps quote in half points

    codes = pd.Series(rng.integers(10_000, 100_000, n), index=df.index).astype(str)
    df["approval_code"] = np.where(approved, "APR-" + codes, "")
    df["rep_limit"] = limit
    df["unit_net"] = df.invoiced_unit_price * (1 - df.discount_pct)
    return df


def _remove_churned(df, rng) -> pd.DataFrame:
    """Accounts whose average price paid rises are more likely to stop buying."""
    df["quarter_no"] = df.month_no // 3
    price_index = np.log(df.unit_net / df.list_2024)
    by_quarter = price_index.groupby([df.customer_id, df.quarter_no]).mean().unstack()
    rise = by_quarter.diff(axis=1).fillna(0).clip(lower=0)
    base = np.log(CFG.churn_base / (1 - CFG.churn_base))
    hazard = 1 / (1 + np.exp(-(base + CFG.churn_price_sensitivity * rise)))
    leaves = rng.random(hazard.shape) < hazard.to_numpy()
    # Nobody can leave after quarter 0 (no history) or after the last quarter (not observable).
    leaves[:, [0, -1]] = False
    # A drift account stays at least until its drift has started, so all of them leak.
    drift_from = df.groupby("customer_id").drift_from.first().replace(np.inf, -1).loc[hazard.index]
    leaves &= np.arange(leaves.shape[1]) > (drift_from.to_numpy() // 3)[:, None]
    last_quarter = pd.Series(np.where(leaves.any(axis=1), leaves.argmax(axis=1), leaves.shape[1]),
                             index=hazard.index)
    return df[df.quarter_no <= df.customer_id.map(last_quarter)].reset_index(drop=True)


def _add_quantities(df, rng) -> pd.DataFrame:
    """Demand falls as net price rises, at the category's true elasticity."""
    base = df.tier.map(lambda t: CFG.tiers[t].median_units) * np.sqrt(50 / df.list_2024) * df.pair_scale
    reference = df.list_2024 * (1 - df.contract_discount_pct)
    elasticity = df.category.map(lambda c: CFG.categories[c].elasticity)
    season = 1 + 0.08 * np.sin(2 * np.pi * df.month_no / 12) + 0.003 * df.month_no
    noise = rng.lognormal(0, CFG.quantity_noise, len(df))
    demand = base * (df.unit_net / reference) ** elasticity * season * noise
    df["quantity"] = demand.round().clip(lower=1).astype(int)
    _add_line_amounts(df)
    return df


def _add_line_amounts(df) -> None:
    gross = df.quantity * df.invoiced_unit_price
    df["net_amount"] = (gross * (1 - df.discount_pct)).round(2)
    df["drift_amt"] = (df.quantity * (df.contract_price - df.invoiced_unit_price)).round(2)
    over_limit = (df.discount_pct - df.rep_limit).clip(lower=0).where(df.approval_code == "", 0)
    df["unauth_amt"] = (gross * over_limit).round(2)
    df["contract_rebate"] = (df.net_amount * df.contract_rebate_pct).round(2)


def _add_freight_and_rebates(df, rng) -> pd.DataFrame:
    n = len(df)
    df["freight_cost"] = (df.quantity * df.list_price * rng.uniform(*CFG.freight_cost_range, n)).round(2)
    billable = df.freight_terms == "PREPAID_ADD"
    missed = billable & (rng.random(n) < CFG.unbilled_freight_share)
    # 70% of misses are billed nothing; the rest are billed in part.
    part = np.where(rng.random(n) < 0.70, 0.0, rng.uniform(0.3, 0.7, n))
    df["freight_billed"] = (df.freight_cost * np.where(missed, part, 1.0)).round(2).where(billable, 0.0)
    df["unbilled_freight_amt"] = (df.freight_cost - df.freight_billed).round(2).where(billable, 0.0)

    excess = rng.random(n) < CFG.excess_rebate_share
    df["excess_rebate_amt"] = (df.net_amount * rng.uniform(0.01, 0.05, n)).round(2).where(excess, 0.0)
    _add_rebate_posting(df, rng)
    return df


def _add_rebate_posting(df, rng) -> None:
    df["rebate_amount"] = (df.contract_rebate + df.excess_rebate_amt).round(2)
    posted = df.invoice_date + pd.to_timedelta(rng.integers(30, 91, len(df)), unit="D")
    df["rebate_posted_date"] = posted.where(df.rebate_amount != 0)


def _number_invoices(df) -> pd.DataFrame:
    """Lines an account orders on the same day share one invoice."""
    df = df.sort_values(["invoice_date", "customer_id", "sku"], ignore_index=True)
    order = df.groupby(["invoice_date", "customer_id"], sort=True)
    df["invoice_no"] = (order.ngroup() + 1).map("INV-{:06d}".format)
    df["line_no"] = order.cumcount() + 1
    return df


def _build_returns(sales, rng) -> pd.DataFrame:
    """Credit notes: part or all of an earlier sale, reversed on the same price terms."""
    # Returns arrive within 20 business days, so stop early enough to stay in the window.
    early = sales.index[sales.invoice_date <= pd.Timestamp(CFG.end) - pd.Timedelta(days=30)]
    picked = np.sort(rng.choice(early, round(len(sales) * CFG.return_rate), replace=False))
    r = sales.loc[picked].reset_index(drop=True)
    n = len(r)
    sold, sold_rebate = r.quantity, r.excess_rebate_amt
    returned = np.ceil(sold * rng.uniform(0.1, 1.0, n)).astype(int)
    r["quantity"] = -returned
    dates = np.busday_offset(r.invoice_date.to_numpy().astype("datetime64[D]"), rng.integers(4, 21, n))
    r["invoice_date"] = pd.Series(dates).astype(sales.invoice_date.dtype)
    r["invoice_no"] = [f"CRN-{i:06d}" for i in range(1, n + 1)]
    r["line_no"] = 1
    _add_line_amounts(r)
    r[["freight_cost", "freight_billed", "unbilled_freight_amt"]] = 0.0   # outbound freight is not refunded
    r["excess_rebate_amt"] = (-sold_rebate * returned / sold).round(2)
    _add_rebate_posting(r, rng)
    return r
