# Input data format

To use your own data, put these four CSV files in `data/raw/`. File and column names must match exactly. Column order does not matter, and extra columns are ignored.

If something does not fit, `load_mysql.py` stops, says what to fix and keeps the last good load.

Then run the pipeline without `generate_data.py` and `reconcile.py`, which only work with the generated data:

```bash
python src/load_mysql.py
python src/export_bi.py
python src/build_page.py
python src/run_questions.py
python src/generate_memo.py --dry-run
```

**What to expect**
- **Any period works.** The calendar and the year-on-year comparison follow the dates in the data.
- **Minimum size** is `MIN_INVOICE_LINES` in `.env`. It guards against half-exported files.
- **Tiers** must be Platinum, Gold or Silver, and rep levels Rep, Senior or Manager. Discounts, rebates and limits come from your files.
- **The recovery estimate needs enough history** to see accounts leave. If there are too few, `export_bi.py` says so and stops. The SQL results still work.
- **Dashboard captions** were written for the sample data. The figures refresh, but check the titles.

**In every file**
- Save as CSV (UTF-8), separated by commas.
- Write percentages as decimals: 5% is `0.05`.
- Write amounts as plain numbers, without currency signs or thousands separators: `5018.85`.

## `customers.csv`

One row per customer.

| Column | What to put in it | Example |
|---|---|---|
| `customer_id` | Unique ID, up to 10 characters | `C001` |
| `customer_name` | Name | `Brask Power Services` |
| `industry` | Industry | `Energy` |
| `region` | Region, up to 10 characters | `South` |
| `tier` | `Platinum`, `Gold` or `Silver` | `Gold` |
| `contract_discount_pct` | Agreed discount off list price | `0.10` |
| `contract_rebate_pct` | Agreed rebate on net sales; `0` if none | `0.015` |
| `freight_terms` | `PREPAID_ADD` if the customer should be billed for freight, `INCLUDED` if not | `INCLUDED` |
| `onboard_date` | Date the customer joined, as YYYY-MM-DD | `2020-10-01` |

## `products.csv`

One row per product.

| Column | What to put in it | Example |
|---|---|---|
| `sku` | Unique product code, up to 20 characters | `SAF-01` |
| `product_name` | Name | `Cut-Resistant Gloves` |
| `category` | Category. Price elasticity is estimated for each one | `Safety Equipment` |
| `current_list_price` | List price today | `24.77` |
| `current_unit_cost` | Unit cost today | `13.04` |

## `reps.csv`

One row per sales rep.

| Column | What to put in it | Example |
|---|---|---|
| `rep_id` | Unique ID, up to 10 characters | `R01` |
| `rep_name` | Name | `Olga Brandt` |
| `region` | Region, up to 10 characters | `North` |
| `rep_level` | `Rep`, `Senior` or `Manager` | `Rep` |
| `max_discount_pct` | Largest discount this rep may give without approval | `0.05` |

## `invoices_raw.csv`

One row per invoice line.

| Column | What to put in it | Example |
|---|---|---|
| `invoice_no` | Invoice number, up to 20 characters | `INV-000001` |
| `line_no` | Line number within the invoice | `1` |
| `invoice_date` | See the date formats below | `2024-01-01` |
| `customer_id` | Must exist in `customers.csv` | `C001` |
| `sku` | Must exist in `products.csv` | `BRG-03` |
| `rep_id` | Must exist in `reps.csv` | `R06` |
| `quantity` | Whole number. Negative for a return, never zero | `95` |
| `list_price` | List price on the invoice date | `58.70` |
| `unit_cost` | Unit cost on the invoice date | `35.58` |
| `invoiced_unit_price` | Unit price charged, before the rep's extra discount | `52.83` |
| `discount_pct` | The rep's extra discount. Blank is allowed: it is worked out from `net_amount` | `0.0000` |
| `approval_code` | Code if a discount above the limit was approved, otherwise blank | `APR-12345` |
| `net_amount` | `quantity` × `invoiced_unit_price` × (1 − `discount_pct`), to the cent | `5018.85` |
| `freight_cost` | What the shipment cost you | `256.21` |
| `freight_billed` | What the customer was charged for it. Blank means unknown, not zero | `0.00` |
| `rebate_amount` | Total rebate paid on this line; `0` if none | `75.28` |
| `rebate_posted_date` | Date the rebate was paid, as YYYY-MM-DD, otherwise blank | `2024-02-16` |

**Invoice dates** can use any of these formats, even mixed in one file:

| Format | 5 March 2024 is written |
|---|---|
| YYYY-MM-DD | `2024-03-05` |
| DD/MM/YYYY (slashes, day first) | `05/03/2024` |
| MM-DD-YYYY (dashes, month first) | `03-05-2024` |
| DD-Mon-YYYY | `05-Mar-2024` |

## Rules the load checks

- Repeated lines (same `invoice_no` and `line_no`) are removed. The first copy is kept.
- Every return needs an earlier sale of the same product to the same customer, for at least the same quantity.
- No line may be invoiced above the customer's contract price, which is list price less the contract discount.
- A rebate cannot be dated before its invoice.
- Every month between the first and the last invoice needs at least one sale.
- There must be at least `MIN_INVOICE_LINES` lines. Set it in `.env`; the default is 1,000.
