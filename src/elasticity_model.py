"""Milestone 3: price elasticity by product category.

Run from the repo root, after load_mysql.py:  python src/elasticity_model.py

log(quantity) = elasticity x log(net unit price) + account-SKU effect + month effect

The account-SKU effect removes "big accounts get low prices" and "cheap items sell more".
The month effect removes season and trend. What is left is how the same account changes its
order of the same SKU when its price changes.
"""
import numpy as np
import pandas as pd
import statsmodels.api as sm

from db import get_connection, query


def load_lines(conn) -> pd.DataFrame:
    """Every invoice line from vw_line_economics, plus the customer facts the models need."""
    lines = query(conn, """
        SELECT v.invoice_line_key, v.customer_id, v.tier, v.sku, v.category, v.yr_month, d.full_date AS invoice_date,
               v.quantity, v.is_return, v.list_price, v.invoiced_unit_price * (1 - v.discount_pct) AS net_unit_price,
               v.contract_revenue, v.net_amount, v.contract_rebate_amt, v.absorbed_freight_amt, v.cost_of_goods,
               v.total_leakage_amt, v.pocket_margin, c.contract_rebate_pct, c.onboard_date
        FROM vw_line_economics v
        JOIN dim_customer c ON c.customer_key = v.customer_key
        JOIN dim_date d ON d.date_key = v.invoice_date_key
        ORDER BY v.invoice_line_key""")
    if lines.empty:
        raise SystemExit("No invoice lines in MySQL. Run: python src/load_mysql.py")
    text = ["customer_id", "tier", "sku", "category", "yr_month", "invoice_date", "onboard_date"]
    numeric = lines.columns.difference(text)
    lines[numeric] = lines[numeric].astype(float)
    for col in ("invoice_date", "onboard_date"):
        lines[col] = pd.to_datetime(lines[col])
    return lines


def estimate_elasticity(lines: pd.DataFrame) -> pd.DataFrame:
    """One row per category: elasticity with a 95% confidence interval, clustered by account."""
    sales = lines[lines.is_return == 0]
    rows = []
    for category, g in sales.groupby("category"):
        pair = g.groupby(["customer_id", "sku"]).ngroup().to_numpy()
        month = g.groupby("yr_month").ngroup().to_numpy()
        y = _remove_effects(np.log(g.quantity.to_numpy(float)), pair, month)
        x = _remove_effects(np.log(g.net_unit_price.to_numpy(float)), pair, month)
        account = g.groupby("customer_id").ngroup().to_numpy()
        fit = sm.OLS(y, x).fit(cov_type="cluster", cov_kwds={"groups": account}, use_t=True)
        low, high = fit.conf_int()[0]
        rows.append({"category": category, "elasticity": fit.params[0], "ci_low": low, "ci_high": high,
                     "n_obs": len(g)})
    return pd.DataFrame(rows)


def _remove_effects(values: np.ndarray, *groups: np.ndarray) -> np.ndarray:
    """Subtract group means in turn until they are all zero (same result as one dummy per group)."""
    counts = [np.bincount(g) for g in groups]
    for _ in range(500):
        before = values
        for g, n in zip(groups, counts):
            values = values - (np.bincount(g, weights=values) / n)[g]
        if np.abs(values - before).max() < 1e-10:
            return values
    raise RuntimeError("Fixed effects did not converge")


def main() -> None:
    conn = get_connection()
    result = estimate_elasticity(load_lines(conn))
    conn.close()
    print("PRICE ELASTICITY BY CATEGORY (95% confidence interval)")
    print(result.to_string(index=False, formatters={c: "{:.2f}".format for c in ("elasticity", "ci_low", "ci_high")}
                                                   | {"n_obs": "{:,}".format}))


if __name__ == "__main__":
    main()
