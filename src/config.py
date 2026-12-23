"""All generator settings in one place. These are inputs, not findings."""
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
TRUTH_DIR = ROOT / "data" / "ground_truth"

REGIONS = ("North", "South", "East", "West")
LEAK_COLS = ["drift_amt", "unauth_amt", "excess_rebate_amt", "unbilled_freight_amt"]


@dataclass(frozen=True)
class Tier:
    accounts: int
    discount_pct: float        # contract discount off list
    rebate_pct: float          # contract rebate on net sales
    median_units: int          # typical units per line for a $50 item
    freight_included_share: float


@dataclass(frozen=True)
class Category:
    prefix: str
    elasticity: float          # true value; Milestone 3 must recover it
    price_range: tuple[float, float]
    items: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    seed: int = 42
    start: str = "2024-01-01"
    end: str = "2025-12-31"
    price_increase_date: str = "2025-01-01"

    # Volume
    skus_per_account: tuple[int, int] = (17, 21)
    monthly_buy_rate: float = 0.85
    quantity_noise: float = 0.35
    return_rate: float = 0.02

    # Discretionary discounts (shares of all sales lines)
    discounted_share: float = 0.35
    unauthorized_share: float = 0.12
    approved_over_limit_share: float = 0.20      # of the authorized discounts
    offender_reps: int = 4
    offender_share_of_breaches: float = 0.50

    # Other leakage
    drift_accounts: int = 15
    drift_start_month: tuple[int, int] = (3, 18)  # months after the start date
    excess_rebate_share: float = 0.08
    freight_cost_range: tuple[float, float] = (0.035, 0.065)   # share of list value
    unbilled_freight_share: float = 0.15

    # Quarterly churn: logistic in the rise in average price paid
    churn_base: float = 0.025
    churn_price_sensitivity: float = 25.0

    # Data defects (shares of raw rows)
    duplicate_share: float = 0.02
    reformatted_duplicate_share: float = 1 / 3    # duplicates written in another date format
    null_share: float = 0.03
    date_format_mix: tuple[float, ...] = (0.70, 0.15, 0.10, 0.05)

    tiers: dict = field(default_factory=lambda: {
        "Platinum": Tier(25, 0.18, 0.03, 120, 0.50),
        "Gold": Tier(50, 0.10, 0.015, 70, 0.30),
        "Silver": Tier(75, 0.04, 0.0, 40, 0.15),
    })
    rep_limits: dict = field(default_factory=lambda: {"Rep": 0.05, "Senior": 0.08, "Manager": 0.12})
    levels_per_region: tuple[str, ...] = ("Rep", "Rep", "Senior", "Manager")
    categories: dict = field(default_factory=lambda: {
        "Safety Equipment": Category("SAF", -0.6, (12, 90), (
            "Cut-Resistant Gloves", "Safety Helmet", "Welding Shield", "Ear Defender",
            "Hi-Vis Vest", "Respirator Mask", "Fall Harness Clip", "Chemical Goggles")),
        "Bearings": Category("BRG", -0.9, (15, 110), (
            "Deep Groove Bearing", "Tapered Roller Bearing", "Thrust Bearing", "Needle Bearing",
            "Pillow Block Unit", "Flanged Bearing", "Angular Contact Bearing", "Linear Bearing")),
        "Electrical": Category("ELE", -1.2, (10, 120), (
            "Contactor 25A", "Circuit Breaker 3P", "Terminal Block Set", "Control Relay",
            "Cable Gland Pack", "Limit Switch", "Power Supply 24V", "Proximity Sensor")),
        "Fasteners": Category("FAS", -1.6, (8, 45), (
            "Hex Bolt Box M8", "Hex Bolt Box M12", "Lock Nut Box", "Threaded Rod Pack",
            "Anchor Bolt Pack", "Washer Assortment", "Socket Screw Box", "Rivet Case")),
        "Power Tools": Category("PWT", -2.1, (90, 320), (
            "Impact Driver", "Angle Grinder", "Rotary Hammer", "Cordless Drill",
            "Orbital Sander", "Band Saw Compact", "Heat Gun", "Die Grinder")),
    })


CFG = Config()
