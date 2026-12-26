"""Milestone 3: how much extra churn a price increase is likely to cause.

Logistic regression on one row per account and quarter: did the account stop buying after a
quarter in which its average price rose? Few accounts leave, so the estimate is uncertain.
Refitting on resampled accounts (bootstrap) shows how uncertain.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm

from config import CFG

FEATURES = ["price_rise", "tenure_years"]
N_BOOT = 1_000
MIN_LOST_ACCOUNTS = 10   # with fewer, the resamples swing too wildly to mean anything
QUIET_MONTHS = 3        # an account with no purchase for this long at the end of the data has churned


@dataclass(frozen=True)
class ChurnModel:
    params: np.ndarray       # intercept, price_rise, tenure_years
    draws: np.ndarray        # one row of params per bootstrap sample
    tenure: np.ndarray       # tenure values to average over
    events: int
    accounts: int

    def added_churn(self, price_increase_pct, percentile: float = 50):
        """Extra probability that an account leaves in the quarter after a price increase.

        percentile picks from the bootstrap range: 90 is a cautious view, 10 a hopeful one.
        A sample where price increases appear to REDUCE churn counts as zero, not as a benefit.
        """
        rise = np.log1p(np.atleast_1d(np.asarray(price_increase_pct, dtype=float)))
        intercept, slope, tenure_slope = self.draws.T
        base = intercept[:, None] + tenure_slope[:, None] * self.tenure          # draw x tenure
        added = np.array([(_logistic(base + (slope * r)[:, None]) - _logistic(base)).mean(axis=1) for r in rise])
        result = np.percentile(np.clip(added, 0, None), percentile, axis=1)
        return float(result[0]) if np.ndim(price_increase_pct) == 0 else result


def _logistic(x):
    return 1 / (1 + np.exp(-x))


def build_panel(lines: pd.DataFrame) -> pd.DataFrame:
    """One row per account and quarter: price rise on the quarter before, tenure, and whether it was the last.

    The first quarter has no earlier price to compare with, and churn in the last quarter cannot be
    seen yet, so both are left out.
    """
    sales = lines[lines.is_return == 0]
    first_list_price = sales.sort_values("invoice_date").groupby("sku").list_price.first()
    quarter = sales.invoice_date.dt.to_period("Q")
    # Price relative to the SKU's first list price, so a change in what is bought is not a price rise.
    index = np.log(sales.net_unit_price / sales.sku.map(first_list_price)).groupby([sales.customer_id, quarter]).mean()
    rise = index.unstack().diff(axis=1).clip(lower=0).stack().dropna().rename("price_rise")
    panel = rise.rename_axis(["customer_id", "quarter"]).reset_index()

    end = lines.invoice_date.max().to_period("M").end_time
    last_sale = sales.groupby("customer_id").invoice_date.max()
    lost = last_sale[last_sale <= end - pd.DateOffset(months=QUIET_MONTHS)]
    onboard = sales.groupby("customer_id").onboard_date.first()
    panel["tenure_years"] = (panel.quarter.dt.start_time - panel.customer_id.map(onboard)).dt.days / 365.25
    last_quarter = lost.dt.to_period("Q").to_dict()
    panel["churned"] = [last_quarter.get(c) == q for c, q in zip(panel.customer_id, panel.quarter)]
    return panel[panel.quarter < quarter.max()].reset_index(drop=True)


def fit_churn(panel: pd.DataFrame, n_boot: int = N_BOOT, seed: int = CFG.seed) -> ChurnModel:
    lost = int(panel.churned.sum())
    if lost < MIN_LOST_ACCOUNTS:
        raise SystemExit(f"The recovery estimate needs at least {MIN_LOST_ACCOUNTS} accounts that stopped buying; this "
                         f"data has {lost}. Use a longer period or more accounts. The leakage results do not depend on "
                         "this: see load_mysql.py and run_questions.py.")
    x = sm.add_constant(panel[FEATURES].to_numpy(float))
    y = panel.churned.to_numpy(float)
    account = panel.groupby("customer_id").ngroup().to_numpy()
    n = account.max() + 1
    rng = np.random.default_rng(seed)

    def fit(weights):
        return sm.GLM(y, x, family=sm.families.Binomial(), freq_weights=weights).fit().params

    # Resample whole accounts, because quarters of one account are not independent.
    draws = np.array([fit(np.bincount(rng.integers(0, n, n), minlength=n)[account]) for _ in range(n_boot)])
    tenure = panel.groupby("customer_id").tenure_years.mean().to_numpy()
    if len(tenure) > 500:                                   # an even spread is enough for the average
        tenure = np.quantile(tenure, np.linspace(0, 1, 501))
    return ChurnModel(fit(np.ones(len(y))), draws, tenure, int(y.sum()), n)
