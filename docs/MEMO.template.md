# Executive Margin Recovery Memo

**To:** Executive team  |  **Period:** {{kpis.first_month}} to {{kpis.last_month}}

## The headline

We gave away **{{kpis.total_leakage_amt|usdm}}** in margin outside our own pricing rules, equal to {{kpis.leakage_rate|pct}} of contract revenue. Winning all of it back would cost some volume and some customers, so the realistic gain is **{{recovery.scenarios.base.r100.net|usdm}}**, or {{recovery.scenarios.base.r100.net_per_year|usdm}} a year. The range is {{recovery.scenarios.pessimistic.r100.net|usdm}} to {{recovery.scenarios.optimistic.r100.net|usdm}}.

## Where margin leaks

| Source | Amount | Share of leakage | Accounts affected |
|---|---:|---:|---:|
| {{leakage.ranked.0.name}} | {{leakage.ranked.0.amount|usdm}} | {{leakage.ranked.0.share|pct}} | {{leakage.ranked.0.accounts|int}} |
| {{leakage.ranked.1.name}} | {{leakage.ranked.1.amount|usdm}} | {{leakage.ranked.1.share|pct}} | {{leakage.ranked.1.accounts|int}} |
| {{leakage.ranked.2.name}} | {{leakage.ranked.2.amount|usdm}} | {{leakage.ranked.2.share|pct}} | {{leakage.ranked.2.accounts|int}} |
| {{leakage.ranked.3.name}} | {{leakage.ranked.3.amount|usdm}} | {{leakage.ranked.3.share|pct}} | {{leakage.ranked.3.accounts|int}} |

- **By rep:** {{leakage.top_unauthorized_reps.count|int}} of {{leakage.top_unauthorized_reps.total_reps|int}} reps ({{leakage.top_unauthorized_reps.names}}) account for {{leakage.top_unauthorized_reps.share|pct}} of unauthorized discounts.
- **By account:** the top {{leakage.top_accounts_count|int}} accounts, led by {{leakage.top_accounts.0.name}} ({{leakage.top_accounts.0.amount|usdm}}), make up {{kpis.top10_account_share|pct}} of all leakage.

## What to do

- **Stop unapproved discounts (VP Sales).** Block any discount above a rep's limit unless it has an approval code, starting with the reps named above. At stake: {{leakage.by_type.unauthorized_discount.amount|usdm}}.
- **Correct prices and rebates (Pricing and Finance).** Move the {{leakage.by_type.price_drift.accounts|int}} drifted accounts back to contract price, in steps of no more than {{recovery.guardrail.max_price_increase|pct}}. Check every rebate against contract before paying it. At stake: {{leakage.by_type.price_drift.amount|usdm}} and {{leakage.by_type.excess_rebate.amount|usdm}}.
- **Bill the freight we are owed (Logistics and Billing).** Check for missing freight before each invoice goes out. At stake: {{leakage.by_type.unbilled_freight.amount|usdm}}.

**Discount limits also need a review.** To keep a {{recovery.guardrail.margin_floor|pct}} pocket margin, {{recovery.guardrail.tightest_discount.tier}} {{recovery.guardrail.tightest_discount.category}} can take a discount of only {{recovery.guardrail.tightest_discount.limit|pct}}. Reps may currently give {{recovery.guardrail.lowest_rep_limit|pct}} to {{recovery.guardrail.highest_rep_limit|pct}} without approval, depending on level.

## Risks and assumptions

- **Churn is the main unknown.** Only {{recovery.churn.accounts_lost|int}} of {{recovery.churn.accounts|int}} accounts stopped buying, and the evidence is {{recovery.churn.evidence}}. Churn losses could be higher than the range above, so the price limit is set cautiously.
- **The realistic gain assumes everything is recovered at once.** For {{recovery.guardrail.accounts_above_limit_at_full_recovery|int}} of {{recovery.churn.accounts|int}} accounts, that would exceed the {{recovery.guardrail.max_price_increase|pct}} step limit. Phasing it in will bring the gain in more slowly.
- **All recovered leakage is treated as a price increase to the customer.** This is deliberately conservative.
- **Some freight is unknown.** Billing data is missing on {{data_quality.unknown_freight_lines|int}} lines. They are left out, so actual leakage may be higher.
