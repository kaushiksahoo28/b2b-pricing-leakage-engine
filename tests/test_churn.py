"""Milestone 3 checks: churn model and its uncertainty range."""
import numpy as np
import pandas as pd
import pytest

from churn import build_panel, fit_churn
from config import CFG
from elasticity_model import load_lines


@pytest.fixture(scope="module")
def panel(conn, counts):
    return build_panel(load_lines(conn))


@pytest.fixture(scope="module")
def big_model():
    """Many accounts with a known effect: base churn 2.5% a quarter, slope 25 on the log price rise."""
    rng = np.random.default_rng(CFG.seed)
    n = 20_000
    rise = np.abs(rng.normal(0, 0.03, n))
    p = 1 / (1 + np.exp(-(np.log(0.025 / 0.975) + 25 * rise)))
    return fit_churn(pd.DataFrame({"customer_id": np.repeat(np.arange(n // 5), 5), "price_rise": rise,
                                   "tenure_years": rng.uniform(1, 8, n), "churned": rng.random(n) < p}), n_boot=50)


def test_added_churn_rises_with_the_price_increase(big_model):
    assert big_model.added_churn(0.05) > big_model.added_churn(0.01) >= 0
    assert big_model.added_churn(0) == 0


def test_model_recovers_a_known_effect(big_model):
    base = 0.025
    odds = base / (1 - base) * 1.03 ** 25
    assert big_model.added_churn(0.03) == pytest.approx(odds / (1 + odds) - base, rel=0.15)


def test_percentiles_are_ordered(panel):
    model = fit_churn(panel, n_boot=200)
    low, mid, high = (model.added_churn(0.03, q) for q in (10, 50, 90))
    assert 0 <= low < mid < high


def test_same_seed_gives_the_same_model(panel):
    a, b = fit_churn(panel, n_boot=30), fit_churn(panel, n_boot=30)
    assert (a.draws == b.draws).all()


def test_panel_marks_each_lost_account_once_in_its_last_quarter(panel, data):
    last = data.invoices[data.invoices.quantity > 0].groupby("customer_id").invoice_date.max()
    lost = set(last[last < pd.Timestamp(CFG.end) + pd.Timedelta(days=1) - pd.DateOffset(months=3)].index)
    events = panel[panel.churned]
    assert len(lost) > 0 and set(events.customer_id) == lost and events.customer_id.is_unique
    assert (events.quarter == events.customer_id.map(last.dt.to_period("Q"))).all()
    assert (panel.price_rise >= 0).all() and panel.notna().all().all()
    # Churn in the final quarter cannot be seen yet, so that quarter is not in the panel.
    assert panel.quarter.max() < pd.Period(CFG.end, "Q")
