"""Milestone 1: generate the raw data files and print a summary read back from disk.

Run from the repo root:  python src/generate_data.py
"""
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from config import CFG, LEAK_COLS, RAW_DIR, TRUTH_DIR
from generate_dimensions import build_customers, build_products, build_reps
from generate_invoices import build_invoices
from inject_defects import DATE_PATTERNS, inject_defects

FILES = {
    "raw": ["customers.csv", "products.csv", "reps.csv", "invoices_raw.csv"],
    "truth": ["leakage_labels.csv"],
}


class Dataset(NamedTuple):
    customers: pd.DataFrame
    products: pd.DataFrame
    reps: pd.DataFrame
    invoices: pd.DataFrame     # clean lines, before defects
    labels: pd.DataFrame       # answer key
    raw: pd.DataFrame          # messy export


def build_dataset(seed: int = CFG.seed) -> Dataset:
    rng = np.random.default_rng(seed)
    customers, products, reps = build_customers(rng), build_products(rng), build_reps(rng)
    invoices, labels = build_invoices(customers, products, reps, rng)
    return Dataset(customers, products, reps, invoices, labels, inject_defects(invoices, rng))


def write_dataset(raw_dir: Path, truth_dir: Path) -> None:
    data = build_dataset()
    raw_dir.mkdir(parents=True, exist_ok=True)
    truth_dir.mkdir(parents=True, exist_ok=True)
    for name, df in zip(FILES["raw"], (data.customers, data.products, data.reps, data.raw)):
        _write_csv(df, raw_dir / name)
    _write_csv(data.labels, truth_dir / FILES["truth"][0])


def _write_csv(df, path) -> None:
    df.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")   # same bytes on every OS


def print_summary(raw_dir: Path, truth_dir: Path) -> None:
    """Every figure here is computed from the files just written."""
    def read(name):
        return pd.read_csv(raw_dir / name, dtype=str, keep_default_na=False)

    raw, customers, products, reps = (read(f) for f in
                                      ("invoices_raw.csv", "customers.csv", "products.csv", "reps.csv"))
    labels = pd.read_csv(truth_dir / FILES["truth"][0], dtype={"line_no": str})
    key = ["invoice_no", "line_no"]
    n = len(raw)
    dup = raw.duplicated(key)
    clean = raw[~dup].astype({"quantity": int, "list_price": float, "net_amount": float})
    clean = (clean.merge(customers, on="customer_id").merge(labels, on=key, validate="1:1")
                  .merge(reps, on="rep_id", suffixes=("", "_rep")))
    sales = clean[clean.quantity > 0]

    def row(label, value, note=""):
        print(f"  {label:<34}{value:>16}  {note}".rstrip())

    print("\nDATASET")
    row("Raw rows", f"{n:,}")
    row("Unique invoice lines", f"{len(clean):,}")
    row("  of which sales", f"{len(sales):,}")
    row("  of which returns", f"{len(clean) - len(sales):,}")
    row("Accounts / SKUs / reps", f"{len(customers)} / {len(products)} / {len(reps)}")
    row("Accounts by tier", " / ".join(f"{k} {v}" for k, v in customers.tier.value_counts().items()))

    print("\nDELIBERATE DEFECTS (share of raw rows)")
    row("Duplicate rows", f"{dup.sum():,}", f"{dup.mean():.2%}")
    row("  missed by SELECT DISTINCT", f"{dup.sum() - raw.duplicated().sum():,}")
    for col in ("discount_pct", "freight_billed"):
        blank = raw[col] == ""
        row(f"Null {col}", f"{blank.sum():,}", f"{blank.mean():.2%}")
    negative = raw.quantity.astype(int) < 0
    row("Negative quantity", f"{negative.sum():,}", f"{negative.mean():.2%}")
    for pattern, fmt in DATE_PATTERNS.items():
        hits = raw.invoice_date.str.fullmatch(pattern)
        row(f"Date format {fmt}", f"{hits.sum():,}", f"{hits.mean():.2%}")

    contract_price = (clean.list_price * (1 - clean.contract_discount_pct.astype(float))).round(2)
    contract_revenue = (clean.quantity * contract_price).sum()
    total = clean[LEAK_COLS].sum().sum()
    print("\nINJECTED LEAKAGE, net of returns (answer key; share of contract revenue)")
    row("Contract revenue", f"${contract_revenue:,.0f}")
    row("Net invoice revenue", f"${clean.net_amount.sum():,.0f}")
    names = ("Off-tier price drift", "Unauthorized discount", "Excess rebates", "Unbilled freight")
    for col, name in zip(LEAK_COLS, names):
        row(name, f"${clean[col].sum():,.0f}", f"{clean[col].sum() / contract_revenue:.2%}")
    row("Total leakage", f"${total:,.0f}", f"{total / contract_revenue:.2%}")

    breaches = sales[sales.unauth_amt > 0]
    dates = sales.invoice_date.map({text: _parse_date(text) for text in sales.invoice_date.unique()})
    last_order = dates.groupby(sales.customer_id).max()
    cutoff = pd.Timestamp(CFG.end) - pd.DateOffset(months=3) + pd.Timedelta(days=1)
    print("\nPATTERNS BUILT IN")
    row("Sales lines breaching rep limit", f"{len(breaches):,}", f"{len(breaches) / len(sales):.2%} of sales lines")
    row("Breaches from the top 4 reps", f"{breaches.rep_id.value_counts(normalize=True).head(4).sum():.1%}")
    row("Accounts with price drift", f"{sales[sales.drift_amt > 0].customer_id.nunique()}")
    row("Accounts churned", f"{(last_order < cutoff).sum()}", "no order in the last 3 months")


def _parse_date(text: str) -> pd.Timestamp:
    for fmt in DATE_PATTERNS.values():
        parsed = pd.to_datetime(text, format=fmt, errors="coerce")
        if not pd.isna(parsed):
            return parsed
    raise ValueError(f"Unknown date format: {text!r}")


if __name__ == "__main__":
    write_dataset(RAW_DIR, TRUTH_DIR)
    print(f"Wrote {len(FILES['raw'])} files to {RAW_DIR} and the answer key to {TRUTH_DIR}")
    print_summary(RAW_DIR, TRUTH_DIR)
