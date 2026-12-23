"""Build the clean reference tables: customers, products and sales reps."""
import numpy as np
import pandas as pd

from config import CFG, REGIONS

# Invented names; every company below is fictional.
_NAME_START = ("Alder", "Brask", "Corvane", "Dunmere", "Eskell", "Fenwyn", "Gralton", "Harvek",
               "Ironel", "Jorvane", "Keldor", "Lomand", "Marrick", "Norvell", "Ostrane")
_INDUSTRIES = {
    "Manufacturing": ("Fabrication", "Components"),
    "Construction": ("Builders", "Civil Works"),
    "Automotive": ("Motor Parts", "Autoworks"),
    "Energy": ("Power Services", "Energy Systems"),
    "Food Processing": ("Foods", "Packing"),
}
_REP_NAMES = ("Adela Marsh", "Bruno Keane", "Carla Voss", "Devin Oakes", "Elena Frost", "Felix Arden",
              "Gina Holt", "Hugo Lindt", "Irene Calder", "Jonas Reeve", "Kavya Menon", "Liam Thorne",
              "Mira Solano", "Nikhil Bose", "Olga Brandt", "Pavel Stroud")


def build_customers(rng: np.random.Generator) -> pd.DataFrame:
    tiers = rng.permutation([name for name, t in CFG.tiers.items() for _ in range(t.accounts)])
    n = len(tiers)
    names = [(f"{start} {suffix}", industry)
             for start in _NAME_START
             for industry, suffixes in _INDUSTRIES.items()
             for suffix in suffixes]
    picked = [names[i] for i in rng.permutation(len(names))[:n]]
    included = rng.random(n) < [CFG.tiers[t].freight_included_share for t in tiers]
    onboard = pd.Timestamp("2016-01-01") + pd.to_timedelta(rng.integers(0, 365 * 7, n), unit="D")
    return pd.DataFrame({
        "customer_id": [f"C{i:03d}" for i in range(1, n + 1)],
        "customer_name": [name for name, _ in picked],
        "industry": [industry for _, industry in picked],
        "region": rng.permutation(np.resize(REGIONS, n)),
        "tier": tiers,
        "contract_discount_pct": [CFG.tiers[t].discount_pct for t in tiers],
        "contract_rebate_pct": [CFG.tiers[t].rebate_pct for t in tiers],
        "freight_terms": np.where(included, "INCLUDED", "PREPAID_ADD"),
        "onboard_date": onboard.strftime("%Y-%m-%d"),
    })


def build_products(rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for category, c in CFG.categories.items():
        for i, item in enumerate(c.items, 1):
            price = round(rng.uniform(*c.price_range), 2)
            rows.append({
                "sku": f"{c.prefix}-{i:02d}",
                "product_name": item,
                "category": category,
                "current_list_price": price,
                "current_unit_cost": round(price * rng.uniform(0.50, 0.66), 2),
            })
    return pd.DataFrame(rows)


def build_reps(rng: np.random.Generator) -> pd.DataFrame:
    slots = [(region, level) for region in REGIONS for level in CFG.levels_per_region]
    return pd.DataFrame({
        "rep_id": [f"R{i:02d}" for i in range(1, len(slots) + 1)],
        "rep_name": rng.permutation(_REP_NAMES),
        "region": [region for region, _ in slots],
        "rep_level": [level for _, level in slots],
        "max_discount_pct": [CFG.rep_limits[level] for _, level in slots],
    })
