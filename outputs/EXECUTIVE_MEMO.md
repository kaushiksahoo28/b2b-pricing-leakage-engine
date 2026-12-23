# Executive Margin Recovery Memo

**To:** Executive team  |  **Period:** January 2024 to December 2025

## The headline

We gave away **$4.94M** in margin outside our own pricing rules, equal to 2.1% of contract revenue. Winning all of it back would cost some volume and some customers, so the realistic gain is **$3.01M**, or $1.51M a year. The range is $2.09M to $3.24M.

## Where margin leaks

| Source | Amount | Share of leakage | Accounts affected |
|---|---:|---:|---:|
| Unauthorized discounts | $2.40M | 48.5% | 150 |
| Unbilled freight | $1.05M | 21.3% | 104 |
| Off-tier price drift | $964K | 19.5% | 15 |
| Excess rebates | $526K | 10.6% | 150 |

- **By rep:** 4 of 16 reps (Felix Arden, Pavel Stroud, Liam Thorne, Elena Frost) account for 56.4% of unauthorized discounts.
- **By account:** the top 10 accounts, led by Corvane Fabrication ($161K), make up 25.1% of all leakage.

## What to do

- **Stop unapproved discounts (VP Sales).** Block any discount above a rep's limit unless it has an approval code, starting with the reps named above. At stake: $2.40M.
- **Correct prices and rebates (Pricing and Finance).** Move the 15 drifted accounts back to contract price, in steps of no more than 2.0%. Check every rebate against contract before paying it. At stake: $964K and $526K.
- **Bill the freight we are owed (Logistics and Billing).** Check for missing freight before each invoice goes out. At stake: $1.05M.

**Discount limits also need a review.** To keep a 15.0% pocket margin, Platinum Power Tools can take a discount of only 4.5%. Reps may currently give 5.0% to 12.0% without approval, depending on level.

## Risks and assumptions

- **Churn is the main unknown.** Only 29 of 150 accounts stopped buying, and the evidence is too weak to prove or rule out a link between price increases and lost accounts. Churn losses could be higher than the range above, so the price limit is set cautiously.
- **The realistic gain assumes everything is recovered at once.** For 49 of 150 accounts, that would exceed the 2.0% step limit. Phasing it in will bring the gain in more slowly.
- **All recovered leakage is treated as a price increase to the customer.** This is deliberately conservative.
- **Some freight is unknown.** Billing data is missing on 1,201 lines. They are left out, so actual leakage may be higher.

---
*Based on synthetic data. Leakage rates are generator settings, not market evidence. Every figure is filled in by `src/generate_memo.py` from `outputs/summary/`.*
