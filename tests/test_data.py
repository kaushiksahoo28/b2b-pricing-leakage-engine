"""Milestone 1 checks: dimensions, sales with leakage, and deliberate data defects."""
import numpy as np
import pandas as pd
import pytest

from config import CFG, LEAK_COLS, RAW_DIR, TRUTH_DIR
from generate_data import FILES, build_dataset, write_dataset
from inject_defects import DATE_PATTERNS


@pytest.fixture(scope="session")
def data():
    """The same dataset that `python src/generate_data.py` writes to disk."""
    return build_dataset()


@pytest.fixture(scope="session")
def dims(data):
    return data.customers, data.products, data.reps


@pytest.fixture(scope="session")
def built(data):
    return data.invoices, data.labels


@pytest.fixture(scope="session")
def raw(data):
    return data.raw


@pytest.fixture(scope="session")
def lines(dims, built):
    """Clean invoice lines joined to their reference data and answer-key labels."""
    customers, products, reps = dims
    inv, labels = built
    df = (inv.merge(labels, on=["invoice_no", "line_no"], validate="1:1")
             .merge(customers, on="customer_id", validate="m:1")
             .merge(products, on="sku", validate="m:1")
             .merge(reps, on="rep_id", validate="m:1", suffixes=("", "_rep")))
    assert len(df) == len(inv)
    df["contract_price"] = (df.list_price * (1 - df.contract_discount_pct)).round(2)
    df["contract_rev"] = df.quantity * df.contract_price
    return df


# ---------- Dimensions ----------

def test_customers_have_150_unique_accounts_in_three_tiers(dims):
    customers, _, _ = dims
    assert len(customers) == 150
    assert customers.customer_id.is_unique and customers.customer_name.is_unique
    assert customers.tier.value_counts().to_dict() == {"Silver": 75, "Gold": 50, "Platinum": 25}


def test_contract_terms_match_the_customer_tier(dims):
    customers, _, _ = dims
    terms = customers.groupby("tier")[["contract_discount_pct", "contract_rebate_pct"]].agg(["min", "max"])
    assert terms.loc["Platinum"].tolist() == [0.18, 0.18, 0.03, 0.03]
    assert terms.loc["Gold"].tolist() == [0.10, 0.10, 0.015, 0.015]
    assert terms.loc["Silver"].tolist() == [0.04, 0.04, 0.0, 0.0]
    assert set(customers.freight_terms) == {"PREPAID_ADD", "INCLUDED"}


def test_products_are_40_skus_in_five_equal_categories(dims):
    _, products, _ = dims
    assert len(products) == 40 and products.sku.is_unique and products.product_name.is_unique
    assert products.groupby("category").size().tolist() == [8] * 5


def test_every_product_is_profitable_at_the_deepest_tier_price(dims):
    _, products, _ = dims
    assert (products.current_unit_cost < products.current_list_price * 0.82).all()


def test_reps_cover_every_customer_region_with_limits_by_level(dims):
    customers, _, reps = dims
    assert len(reps) == 16 and reps.rep_id.is_unique
    assert set(reps.region) == set(customers.region) == {"North", "South", "East", "West"}
    limits = reps.groupby("rep_level").max_discount_pct.unique().map(list).to_dict()
    assert limits == {"Rep": [0.05], "Senior": [0.08], "Manager": [0.12]}


# ---------- Sales and leakage ----------

def test_at_least_50000_sales_lines_in_every_one_of_24_months(lines):
    sales = lines[lines.quantity > 0]
    assert len(sales) >= 50_000
    months = sales.invoice_date.dt.to_period("M")
    assert months.nunique() == 24
    assert (str(months.min()), str(months.max())) == ("2024-01", "2025-12")
    assert sales.customer_id.nunique() == 150 and sales.sku.nunique() == 40 and sales.rep_id.nunique() == 16


def test_invoice_line_key_is_unique_and_an_invoice_has_one_customer_date_and_rep(built):
    inv, _ = built
    assert not inv.duplicated(["invoice_no", "line_no"]).any()
    assert (inv.groupby("invoice_no")[["customer_id", "invoice_date", "rep_id"]].nunique() == 1).all().all()


def test_net_amount_recomputes_from_price_quantity_and_discount(built):
    inv, _ = built
    expected = inv.quantity * inv.invoiced_unit_price * (1 - inv.discount_pct)
    assert (expected - inv.net_amount).abs().max() <= 0.0051


def test_reps_only_sell_in_their_own_region(lines):
    assert (lines.region == lines.region_rep).all()


def test_all_four_leakage_types_exist_and_total_2_to_5_pct_of_contract_revenue(lines):
    totals = lines[LEAK_COLS].sum()
    assert (totals > 0).all()
    assert 0.02 <= totals.sum() / lines.contract_rev.sum() <= 0.05


def test_labels_match_the_business_rules(lines):
    """Recompute each leakage type independently, using the PLAN.md definitions."""
    d = lines
    drift = d.quantity * (d.contract_price - d.invoiced_unit_price)
    over = np.where(d.approval_code == "", (d.discount_pct - d.max_discount_pct).clip(lower=0), 0)
    unauth = d.quantity * d.invoiced_unit_price * over
    rebate = d.rebate_amount - (d.net_amount * d.contract_rebate_pct)
    freight = np.where(d.freight_terms == "PREPAID_ADD", d.freight_cost - d.freight_billed, 0)
    for col, expected in zip(LEAK_COLS, (drift, unauth, rebate, freight)):
        assert (d[col] - expected).abs().max() <= 0.011, col


def test_leakage_is_concentrated_enough_to_act_on(lines):
    sales = lines[lines.quantity > 0]
    breaches = sales[sales.unauth_amt > 0]
    assert 0.10 <= len(breaches) / len(sales) <= 0.14
    assert 0.45 <= breaches.rep_id.value_counts(normalize=True).head(4).sum() <= 0.60
    assert sales[sales.drift_amt > 0].customer_id.nunique() == 15
    assert (lines.drift_amt * np.sign(lines.quantity) >= 0).all()  # never invoiced above contract


def test_rebates_post_30_to_90_days_after_the_invoice(built):
    inv, _ = built
    has_rebate = inv.rebate_amount != 0
    assert (inv.rebate_posted_date.notna() == has_rebate).all()
    lag = (inv.rebate_posted_date - inv.invoice_date).dt.days[has_rebate]
    assert lag.min() >= 30 and lag.max() <= 90


def test_every_return_reverses_an_earlier_sale_on_the_same_terms(built):
    inv, _ = built
    returns, sales = inv[inv.quantity < 0], inv[inv.quantity > 0]
    assert 0.015 <= len(returns) / len(sales) <= 0.025
    terms = ["customer_id", "sku", "rep_id", "list_price", "invoiced_unit_price", "discount_pct"]
    m = returns.reset_index().merge(sales, on=terms, suffixes=("", "_sale"))
    ok = (m.invoice_date_sale < m.invoice_date) & (-m.quantity <= m.quantity_sale)
    assert set(m.loc[ok, "index"]) == set(returns.index)


def test_some_accounts_churn_and_it_never_happens_at_once(lines):
    sales = lines[lines.quantity > 0]
    last = sales.groupby("customer_id").invoice_date.max()
    churned = last[last < "2025-10-01"]
    assert 15 <= len(churned) <= 35
    assert churned.dt.to_period("Q").nunique() >= 3


# ---------- Deliberate data defects ----------

KEY = ["invoice_no", "line_no"]


def parse_date(text: str) -> pd.Timestamp:
    """Independent parser for the four source formats, as the SQL load will need."""
    matches = [fmt for pattern, fmt in DATE_PATTERNS.items() if pd.Series([text]).str.fullmatch(pattern)[0]]
    assert len(matches) == 1, f"{text!r} matches {matches}"
    return pd.to_datetime(text, format=matches[0])


def test_about_2_pct_of_raw_rows_are_duplicates(raw):
    assert 0.018 <= raw.duplicated(KEY).mean() <= 0.022


def test_some_duplicates_survive_select_distinct(raw):
    by_key, exact = raw.duplicated(KEY).sum(), raw.duplicated().sum()
    assert 0.25 <= (by_key - exact) / by_key <= 0.42


def test_discount_and_freight_have_2_to_4_pct_nulls(raw):
    assert 0.02 <= (raw.discount_pct == "").mean() <= 0.04
    assert 0.02 <= (raw.freight_billed == "").mean() <= 0.04


def test_returns_appear_as_negative_quantities(raw):
    assert 0.015 <= (raw.quantity.astype(int) < 0).mean() <= 0.025


def test_all_four_date_formats_are_used_and_parse_back_exactly(raw, built):
    counts = [raw.invoice_date.str.fullmatch(p).sum() for p in DATE_PATTERNS]
    assert min(counts) > 0 and sum(counts) == len(raw)
    parsed = raw.invoice_date.map({t: parse_date(t) for t in raw.invoice_date.unique()})
    truth = built[0].assign(line_no=lambda d: d.line_no.astype(str)).set_index(KEY).invoice_date
    assert (parsed.to_numpy() == truth.loc[pd.MultiIndex.from_frame(raw[KEY])].to_numpy()).all()


def test_defects_never_lose_a_line_or_change_an_amount(raw, built):
    clean = built[0].set_index(KEY).sort_index()
    dedup = raw.drop_duplicates(KEY).astype({"line_no": int}).set_index(KEY).sort_index()
    assert dedup.index.equals(clean.index)
    for col in ("quantity", "list_price", "unit_cost", "invoiced_unit_price", "net_amount",
                "freight_cost", "rebate_amount"):
        assert np.allclose(dedup[col].astype(float), clean[col], atol=1e-9), col


def test_null_discounts_can_be_recovered_from_net_amount(raw, built):
    truth = built[0].assign(line_no=lambda d: d.line_no.astype(str)).set_index(KEY).discount_pct
    gone = raw[raw.discount_pct == ""]
    derived = 1 - gone.net_amount.astype(float) / (gone.quantity.astype(int) * gone.invoiced_unit_price.astype(float))
    assert np.abs(derived.to_numpy() - truth.loc[pd.MultiIndex.from_frame(gone[KEY])].to_numpy()).max() <= 0.0005


# ---------- Files on disk ----------

def test_generator_is_byte_for_byte_reproducible(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    write_dataset(a / "raw", a / "truth")
    write_dataset(b / "raw", b / "truth")
    names = sorted(p.relative_to(a) for p in a.rglob("*.csv"))
    assert len(names) == 5
    assert all((a / n).read_bytes() == (b / n).read_bytes() for n in names)


def test_files_in_data_folder_match_the_current_code(tmp_path):
    on_disk = [RAW_DIR / f for f in FILES["raw"]] + [TRUTH_DIR / f for f in FILES["truth"]]
    if not all(p.exists() for p in on_disk):
        pytest.skip("data/ is missing: run `python src/generate_data.py` first")
    write_dataset(tmp_path / "raw", tmp_path / "truth")
    for path, sub in [(p, "raw") for p in on_disk[:4]] + [(on_disk[4], "truth")]:
        assert path.read_bytes() == (tmp_path / sub / path.name).read_bytes(), f"{path.name} is stale"


def test_answer_key_is_kept_out_of_the_raw_data(raw):
    assert "leakage_labels.csv" not in FILES["raw"]
    assert not set(LEAK_COLS) & set(raw.columns)
