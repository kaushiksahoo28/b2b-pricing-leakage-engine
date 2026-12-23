"""Turn clean invoice lines into a messy source-system export (every value is text)."""
import numpy as np
import pandas as pd

from config import CFG

# Each format has its own separator and field widths, so no date is ambiguous.
DATE_PATTERNS = {
    r"\d{4}-\d{2}-\d{2}": "%Y-%m-%d",       # 2024-03-05
    r"\d{2}/\d{2}/\d{4}": "%d/%m/%Y",       # 05/03/2024 (day first)
    r"\d{2}-\d{2}-\d{4}": "%m-%d-%Y",       # 03-05-2024 (month first)
    r"\d{2}-[A-Z][a-z]{2}-\d{4}": "%d-%b-%Y",  # 05-Mar-2024
}
_FORMATS = list(DATE_PATTERNS.values())
_MONEY = ["list_price", "unit_cost", "invoiced_unit_price", "net_amount",
          "freight_cost", "freight_billed", "rebate_amount"]


def inject_defects(invoices: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    n = len(invoices)
    raw = _as_text(invoices)
    fmt = rng.choice(len(_FORMATS), n, p=CFG.date_format_mix)
    raw["invoice_date"] = _format_dates(invoices.invoice_date, fmt)
    for col in ("discount_pct", "freight_billed"):
        raw.loc[rng.random(n) < CFG.null_share, col] = ""
    return _add_duplicates(raw, invoices.invoice_date, fmt, rng)


def _as_text(invoices) -> pd.DataFrame:
    raw = pd.DataFrame(index=invoices.index)
    for col in invoices.columns:
        if col in _MONEY:
            raw[col] = invoices[col].map("{:.2f}".format)
        elif col == "discount_pct":
            raw[col] = invoices[col].map("{:.4f}".format)
        elif col == "rebate_posted_date":
            raw[col] = invoices[col].dt.strftime("%Y-%m-%d").fillna("")
        else:
            raw[col] = invoices[col].astype(str)
    return raw


def _format_dates(dates, fmt) -> np.ndarray:
    return np.choose(fmt, [dates.dt.strftime(f).to_numpy(dtype=object) for f in _FORMATS])


def _add_duplicates(raw, dates, fmt, rng) -> pd.DataFrame:
    n = len(raw)
    count = round(n * CFG.duplicate_share / (1 - CFG.duplicate_share))
    picked = rng.choice(n, count, replace=False)
    dup = raw.iloc[picked].copy()
    changed = rng.random(count) < CFG.reformatted_duplicate_share
    new_fmt = np.where(changed, (fmt[picked] + rng.integers(1, len(_FORMATS), count)) % len(_FORMATS), fmt[picked])
    dup["invoice_date"] = _format_dates(dates.iloc[picked], new_fmt)
    # Re-exported rows show up a little later in the file, not right beside the original.
    position = np.concatenate([np.arange(n), picked + rng.integers(1, 500, count) + 0.5])
    return pd.concat([raw, dup]).iloc[np.argsort(position, kind="stable")].reset_index(drop=True)
