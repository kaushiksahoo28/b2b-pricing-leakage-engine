"""Milestone 3 checks: price elasticity by category."""
import numpy as np
import pandas as pd
import pytest

from config import CFG
from elasticity_model import estimate_elasticity, load_lines


@pytest.fixture(scope="module")
def lines(conn, counts):
    return load_lines(conn)


@pytest.fixture(scope="module")
def estimates(lines):
    return estimate_elasticity(lines)


def test_estimates_recover_the_true_elasticities(estimates):
    truth = {name: c.elasticity for name, c in CFG.categories.items()}
    assert set(estimates.category) == set(truth)
    assert ((estimates.elasticity - estimates.category.map(truth)).abs() <= 0.30).all()
    assert ((estimates.ci_low < estimates.elasticity) & (estimates.elasticity < estimates.ci_high)).all()


def test_returns_do_not_change_the_result(lines, estimates):
    assert (lines.is_return == 1).any()
    pd.testing.assert_frame_equal(estimate_elasticity(lines[lines.is_return == 0]), estimates)


def test_big_accounts_with_low_prices_do_not_bias_the_estimate():
    """Larger accounts get lower prices. Comparing across accounts would overstate elasticity."""
    rng = np.random.default_rng(CFG.seed)
    n_acc, n_months = 60, 24
    size = np.repeat(np.linspace(0, 2, n_acc), n_months)
    log_price = 3 - 0.3 * size + rng.normal(0, 0.05, len(size))
    log_qty = 4 + size - 1.0 * log_price + rng.normal(0, 0.1, len(size))
    lines = pd.DataFrame({"customer_id": np.repeat(np.arange(n_acc), n_months), "sku": "X", "category": "Test",
                          "yr_month": np.tile(np.arange(n_months), n_acc), "is_return": 0,
                          "quantity": np.exp(log_qty), "net_unit_price": np.exp(log_price)})
    naive = np.polyfit(log_price, log_qty, 1)[0]
    result = estimate_elasticity(lines).iloc[0]
    assert naive < -2 and result.elasticity == pytest.approx(-1.0, abs=0.15)
