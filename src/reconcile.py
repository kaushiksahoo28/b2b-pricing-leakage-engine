"""Compare the leakage found by the SQL views with the generator's answer key.

Run from the repo root, after load_mysql.py:  python src/reconcile.py
The answer key is read from disk and never loaded into MySQL.
"""
from pathlib import Path

import pandas as pd

from config import LEAK_COLS, TRUTH_DIR
from db import get_connection, query

KEY = ["invoice_no", "line_no"]
TOTALS = {
    "vw_line_economics": "SELECT SUM(total_leakage_amt) FROM vw_line_economics",
    "vw_margin_waterfall": "SELECT -SUM(amount) FROM vw_margin_waterfall WHERE step_type = 'LEAKAGE'",
    "vw_leakage_by_account": "SELECT SUM(total_leakage_amt) FROM vw_leakage_by_account",
    "vw_leakage_kpis": "SELECT total_leakage_amt FROM vw_leakage_kpis",
}


def reconcile(conn, truth_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (summary per leakage type, line-level comparison).

    'unknown_freight' is leakage the source data cannot show, because freight billed is missing
    on those lines. 'observable' is the rest: what the views should find.
    """
    key = pd.read_csv(truth_dir / "leakage_labels.csv")
    found = query(conn, f"SELECT {', '.join(KEY + LEAK_COLS)}, freight_known FROM vw_line_economics")
    found[LEAK_COLS] = found[LEAK_COLS].astype(float)
    lines = found.merge(key, on=KEY, how="outer", suffixes=("", "_key"), validate="1:1", indicator=True)
    if (lines._merge != "both").any():
        raise SystemExit("The loaded lines and the answer key do not cover the same invoices. "
                         "Rerun generate_data.py, then load_mysql.py.")
    summary = pd.DataFrame({"injected": lines[[f"{c}_key" for c in LEAK_COLS]].sum().to_numpy(),
                            "unknown_freight": 0.0}, index=LEAK_COLS)
    unknown = lines.freight_known == 0
    summary.loc["unbilled_freight_amt", "unknown_freight"] = lines.unbilled_freight_amt_key[unknown].sum()
    lines.loc[unknown, "unbilled_freight_amt_key"] = 0.0
    summary["observable"] = summary.injected - summary.unknown_freight
    summary["detected"] = lines[LEAK_COLS].sum()
    return summary, lines


def view_totals(conn) -> dict:
    return {view: query(conn, sql).iloc[0, 0] for view, sql in TOTALS.items()}


def main() -> None:
    conn = get_connection()
    summary, lines = reconcile(conn, TRUTH_DIR)
    summary.loc["TOTAL"] = summary.sum()
    summary["diff"] = summary.detected - summary.observable
    summary["diff_pct"] = summary["diff"] / summary.observable
    print("DETECTED LEAKAGE vs ANSWER KEY (net of returns)")
    print(summary.to_string(formatters={c: "{:,.2f}".format for c in summary.columns[:-1]}
                                       | {"diff_pct": "{:+.4%}".format}))

    print("\nLINE-LEVEL MATCH")
    for col in LEAK_COLS:
        injected, detected = lines[f"{col}_key"], lines[col]
        print(f"  {col:<22} leaking lines {(injected != 0).sum():>6,}   detected {(detected != 0).sum():>6,}   "
              f"false positives {((injected == 0) & (detected != 0)).sum():>3}   "
              f"missed {((injected != 0) & (detected == 0)).sum():>3}   "
              f"largest line diff ${(injected - detected).abs().max():.2f}")

    print("\nTOTAL LEAKAGE BY VIEW (must be identical)")
    for view, total in view_totals(conn).items():
        print(f"  {view:<24}{total:>16,.2f}")
    conn.close()


if __name__ == "__main__":
    main()
