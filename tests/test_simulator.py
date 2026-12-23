"""Milestone 3 checks: recovery scenarios and guardrails."""
import numpy as np
import pandas as pd
import pytest

from churn import build_panel, fit_churn
from elasticity_model import estimate_elasticity, load_lines
from simulator import (GUARDRAIL_CHURN_PERCENTILE, MAX_ADDED_CHURN, MIN_POCKET_MARGIN, PRICE_STEPS, RATES,
                       churn_price_limits, guardrails, simulate)

KEYS = ["tier", "category"]


class NoChurn:
    def added_churn(self, price_increase_pct, percentile=50):
        return np.zeros_like(np.asarray(price_increase_pct, dtype=float))


@pytest.fixture(scope="module")
def lines(conn, counts):
    return load_lines(conn)


@pytest.fixture(scope="module")
def elasticity(lines):
    return estimate_elasticity(lines)


@pytest.fixture(scope="module")
def churn(lines):
    return fit_churn(build_panel(lines), n_boot=200)


@pytest.fixture(scope="module")
def sim(lines, elasticity, churn):
    return simulate(lines, elasticity, churn, RATES)


@pytest.fixture(scope="module")
def guard(lines, elasticity, churn):
    return guardrails(lines, elasticity, churn)


def test_gross_recovery_is_the_rate_times_total_leakage(sim, lines):
    gross = sim.groupby(["scenario", "recovery_rate"]).gross_recovered.sum()
    for (_, rate), value in gross.items():
        assert value == pytest.approx(rate * lines.total_leakage_amt.sum(), abs=0.01)


def test_net_is_gross_less_both_losses_and_never_more(sim):
    assert (sim.gross_recovered - sim.volume_loss - sim.churn_loss - sim.net_recoverable).abs().max() < 1e-6
    assert (sim.net_recoverable <= sim.gross_recovered).all()


def test_no_recovery_changes_nothing(lines, elasticity, churn):
    zero = simulate(lines, elasticity, churn, [0.0])
    assert (zero[["gross_recovered", "volume_loss", "churn_loss", "net_recoverable"]] == 0).all().all()


def test_without_any_customer_reaction_net_equals_gross(lines, elasticity):
    rigid = elasticity.assign(elasticity=0.0, ci_low=0.0, ci_high=0.0)
    result = simulate(lines, rigid, NoChurn(), [0.5, 1.0])
    assert (result.net_recoverable - result.gross_recovered).abs().max() <= 1e-6


def test_scenarios_are_ordered(sim):
    totals = sim.groupby(["recovery_rate", "scenario"]).net_recoverable.sum().unstack()
    assert (totals.pessimistic <= totals.base).all() and (totals.base <= totals.optimistic).all()


def test_simulation_matches_a_hand_calculation():
    """One $100 sale with $30 margin and $10 leakage, elasticity -1, 5% added churn."""
    class Fixed:
        def added_churn(self, price_increase_pct, percentile=50):
            return np.full(np.shape(price_increase_pct), 0.05)
    line = pd.DataFrame({"customer_id": ["C1"], "tier": ["Gold"], "category": ["X"], "net_amount": [100.0],
                         "total_leakage_amt": [10.0], "pocket_margin": [30.0]})
    e = pd.DataFrame({"category": ["X"], "elasticity": [-1.0], "ci_low": [-1.0], "ci_high": [-1.0]})
    r = simulate(line, e, Fixed(), [1.0]).query("scenario == 'base'").iloc[0]
    kept = 40 / 1.1                                            # margin after volume falls by 1/1.1
    assert r.volume_loss == pytest.approx(40 - kept)
    assert r.churn_loss == pytest.approx(0.05 * kept)
    assert r.net_recoverable == pytest.approx(10 - (40 - kept) - 0.05 * kept)


def test_guardrails_cover_every_tier_and_category_within_bounds(guard):
    assert len(guard) == 15 and not guard.duplicated(KEYS).any()
    assert guard.max_safe_price_increase_pct.between(0, 0.10).all()
    assert (guard.max_safe_price_increase_pct <= guard.margin_only_limit_pct).all()
    assert guard.max_safe_discount_pct.between(0, 1).all()


def test_safe_price_increase_respects_churn_limit_and_next_step_does_not(guard, churn):
    for safe in guard.max_safe_price_increase_pct.unique():
        assert churn.added_churn(safe, GUARDRAIL_CHURN_PERCENTILE) <= MAX_ADDED_CHURN
    limited = guard[guard.limited_by == "churn"]
    for safe in limited.max_safe_price_increase_pct.unique():
        following = PRICE_STEPS[np.searchsorted(PRICE_STEPS, safe + 1e-9)]
        assert churn.added_churn(following, GUARDRAIL_CHURN_PERCENTILE) > MAX_ADDED_CHURN


def test_price_limit_tightens_as_the_churn_view_gets_more_cautious(churn, guard):
    limits = churn_price_limits(churn, [50, 90, 97.5]).set_index("percentile").max_price_increase
    assert limits.is_monotonic_decreasing and limits[50] > limits[97.5]
    assert (guard.max_safe_price_increase_pct <= limits[97.5]).all()


def test_safe_discount_keeps_the_margin_floor(guard, lines):
    """At the safe discount the cell stays at or above the floor; half a point more breaks it."""
    cells = (lines.assign(freight=lines.absorbed_freight_amt, rebate_rate=lines.contract_rebate_pct)
                  .groupby(KEYS).agg(contract=("contract_revenue", "sum"), cost=("cost_of_goods", "sum"),
                                     freight=("freight", "sum"), rebate=("rebate_rate", "first")))
    def margin_pct(discount):
        pocket = cells.contract * (1 - discount) * (1 - cells.rebate) - cells.freight
        return (pocket - cells.cost) / pocket
    safe = guard.set_index(KEYS).max_safe_discount_pct.reindex(cells.index)
    assert (margin_pct(safe)[safe > 0] >= MIN_POCKET_MARGIN - 1e-9).all()
    assert (margin_pct(safe + 0.005) < MIN_POCKET_MARGIN).all()


def test_a_very_elastic_category_gets_no_price_increase(lines, elasticity):
    """With elasticity -8, volume losses outweigh any price gain."""
    fragile = elasticity.assign(elasticity=-8.0, ci_low=-8.0, ci_high=-8.0)
    result = guardrails(lines, fragile, NoChurn())
    assert (result.max_safe_price_increase_pct == 0).all() and (result.limited_by == "margin").all()
