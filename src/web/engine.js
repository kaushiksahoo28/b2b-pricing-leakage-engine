/* Leakage rules and totals for the live page. No page code here, so the tests can run it in Node.
   The rules are the ones in sql/03_analytical_views.sql (vw_line_economics) and sql/transform_fact.sql. */
"use strict";
(function (root) {
  const TYPES = [
    { key: "drift", name: "Off-tier price drift", what: "Invoiced below the customer's contract price" },
    { key: "unauth", name: "Unauthorized discounts", what: "Discount above the rep's limit, with no approval code" },
    { key: "rebate", name: "Excess rebates", what: "Rebate paid beyond the contract rate" },
    { key: "freight", name: "Unbilled freight", what: "Freight the customer agreed to pay but was not charged" },
  ];
  // A cell is [account, rep, category, period, ...measures], with the first four as positions in the lists.
  const ACCOUNT = 0, REP = 1, CATEGORY = 2, PERIOD = 3, FIRST = 4;
  const MEASURES = ["contract", "drift", "unauth", "rebate", "freight", "revenue", "margin"];

  // ---------- Totals ----------

  function totals(cells) {
    const sum = Object.fromEntries(MEASURES.map((m) => [m, 0]));
    for (const cell of cells) MEASURES.forEach((m, i) => { sum[m] += cell[FIRST + i]; });
    sum.leak = sum.drift + sum.unauth + sum.rebate + sum.freight;
    sum.rate = sum.contract ? sum.leak / sum.contract : 0;
    sum.marginRate = sum.revenue ? sum.margin / sum.revenue : 0;
    return sum;
  }

  /* filters: {region, tier, category, rep, account, from, to}. Empty means all. `ignore` leaves one out, so a
     chart that sets a filter keeps showing the other choices. */
  function select(data, filters, ignore) {
    const on = (name) => name !== ignore && filters[name] !== undefined && filters[name] !== "" && filters[name] !== null;
    return data.cells.filter((c) => {
      const account = data.accounts[c[ACCOUNT]];
      return !(on("region") && account.region !== filters.region) && !(on("tier") && account.tier !== filters.tier)
        && !(on("category") && c[CATEGORY] !== +filters.category) && !(on("rep") && c[REP] !== +filters.rep)
        && !(on("account") && c[ACCOUNT] !== +filters.account)
        && !(on("from") && c[PERIOD] < +filters.from) && !(on("to") && c[PERIOD] > +filters.to);
    });
  }

  function groupBy(cells, position) {
    const groups = new Map();
    for (const cell of cells) {
      const key = cell[position];
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(cell);
    }
    return [...groups].map(([key, members]) => ({ key, ...totals(members) }));
  }

  // ---------- Display ----------

  function money(x) {
    const size = Math.abs(x), sign = x < 0 && size >= 0.5 ? "−" : "";
    const grouped = (n, digits) => n.toFixed(digits).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return sign + "$" + (size >= 1e6 ? grouped(size / 1e6, 2) + "M" : size >= 1e3 ? grouped(size / 1e3, 0) + "K" : grouped(size, 0));
  }
  const percent = (x, digits = 1) => (x < 0 ? "−" : "") + Math.abs(x * 100).toFixed(digits) + "%";

  // ---------- Reading a file ----------

  function parseCsv(text) {
    text = text.replace(/^\uFEFF/, "");
    const header = text.slice(0, (text + "\n").search(/\r?\n/));
    const comma = [",", ";", "\t"].sort((a, b) => header.split(b).length - header.split(a).length)[0];
    const rows = [];
    let row = [], field = "", quoted = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (quoted) {
        if (ch !== '"') field += ch;
        else if (text[i + 1] === '"') { field += '"'; i++; } else quoted = false;
      } else if (ch === '"' && field === "") quoted = true;
      else if (ch === comma) { row.push(field); field = ""; }
      else if (ch === "\n" || ch === "\r") {
        if (ch === "\r" && text[i + 1] === "\n") i++;
        row.push(field); rows.push(row); row = []; field = "";
      } else field += ch;
    }
    if (field !== "" || row.length) { row.push(field); rows.push(row); }
    if (quoted) throw new Error("A quoted value is never closed, so the file cannot be read safely.");
    const columns = (rows.shift() || []).map((c) => c.trim());
    return { columns, rows: rows.filter((r) => r.some((v) => v.trim() !== "")) };
  }

  /* Returns NaN for text that is not a plain number, and null for a blank. "12,5" is refused, not read as 125. */
  function number(text) {
    let t = (text === undefined ? "" : String(text)).trim();
    if (t === "") return null;
    const negative = /^\(.*\)$/.test(t);
    t = t.replace(/^\(|\)$/g, "").replace(/[$€£₹\s]/g, "");
    const percentSign = t.endsWith("%");
    if (percentSign) t = t.slice(0, -1);
    if (/^[-+]?\d{1,3}(,\d{3})+(\.\d+)?$/.test(t)) t = t.replace(/,/g, "");
    if (!/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(t)) return NaN;
    return (negative ? -1 : 1) * Number(t) / (percentSign ? 100 : 1);
  }

  const MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split(" ");

  /* Returns "YYYY-MM", or null. Slashes are day first and dashes month first, as in the pipeline, unless the
     column itself shows otherwise (see dateOrders). */
  function month(text, orders) {
    const t = String(text || "").trim().replace(/[T ]\d{1,2}:.*$/, "");
    let m, y, mo, d;
    if ((m = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/.exec(t))) [, y, mo, d] = m;
    else if ((m = /^(\d{1,2})([-/.])(\d{1,2})\2(\d{4})$/.exec(t))) {
      y = m[4];
      [d, mo] = orders[m[2]] === "month" ? [m[3], m[1]] : [m[1], m[3]];
    } else if ((m = /^(\d{1,2})[- ]([A-Za-z]{3})[a-z]*[- ,]+(\d{4})$/.exec(t))) {
      [, d, mo, y] = m;
      mo = MONTHS.indexOf(mo.toLowerCase()) + 1;
    } else return null;
    [y, mo, d] = [+y, +mo, +d];
    if (mo < 1 || mo > 12 || d < 1 || d > new Date(Date.UTC(y, mo, 0)).getUTCDate()) return null;
    return `${y}-${String(mo).padStart(2, "0")}`;
  }

  function dateOrders(values) {
    const orders = { "/": "day", ".": "day", "-": "month" };
    for (const mark of Object.keys(orders)) {
      let first = 0, second = 0;
      for (const v of values) {
        const m = /^(\d{1,2})([-/.])(\d{1,2})\2\d{4}/.exec(String(v || "").trim());
        if (m && m[2] === mark) { if (+m[1] > 12) first++; if (+m[3] > 12) second++; }
      }
      if (first && !second) orders[mark] = "day";
      if (second && !first) orders[mark] = "month";
    }
    return orders;
  }

  // ---------- Columns ----------

  const FIELDS = [
    { key: "customer", label: "Customer", need: true, names: ["customer_id", "customer", "customer_code", "client", "client_id", "account", "account_id", "buyer"] },
    { key: "date", label: "Invoice date", need: true, names: ["invoice_date", "date", "order_date", "billing_date", "posting_date"] },
    { key: "quantity", label: "Quantity", need: true, names: ["quantity", "qty", "units", "invoiced_qty"] },
    { key: "price", label: "Unit price charged", need: true, names: ["invoiced_unit_price", "unit_price", "price", "invoice_price", "selling_price", "net_price"] },
    { key: "contract_price", label: "Contract unit price", names: ["contract_price", "contract_unit_price", "agreed_price", "tier_price"] },
    { key: "list_price", label: "List price", names: ["list_price", "catalog_price", "catalogue_price", "base_price"] },
    { key: "contract_discount", label: "Contract discount off list", names: ["contract_discount_pct", "contract_discount", "agreed_discount", "tier_discount"] },
    { key: "discount", label: "Extra discount given", names: ["discount_pct", "discount", "discount_percent", "extra_discount", "rep_discount"] },
    { key: "limit", label: "Rep's discount limit", names: ["max_discount_pct", "discount_limit", "max_discount", "rep_limit", "approval_limit"] },
    { key: "approval", label: "Approval code", names: ["approval_code", "approval", "approved_by", "approval_id"] },
    { key: "rebate", label: "Rebate paid", names: ["rebate_amount", "rebate", "rebate_paid"] },
    { key: "rebate_pct", label: "Contract rebate rate", names: ["contract_rebate_pct", "rebate_pct", "contract_rebate", "rebate_rate"] },
    { key: "freight_cost", label: "Freight cost", names: ["freight_cost", "shipping_cost", "freight"] },
    { key: "freight_billed", label: "Freight billed", names: ["freight_billed", "freight_charged", "shipping_billed", "shipping_charged"] },
    { key: "freight_terms", label: "Freight terms", names: ["freight_terms", "shipping_terms"] },
    { key: "unit_cost", label: "Unit cost", names: ["unit_cost", "cost", "cogs", "cost_price"] },
    { key: "net_amount", label: "Net amount", names: ["net_amount", "line_total", "net_total", "total", "amount"] },
    { key: "customer_name", label: "Customer name", names: ["customer_name", "client_name", "account_name"] },
    { key: "rep", label: "Sales rep", names: ["rep_name", "rep_id", "rep", "sales_rep", "salesperson", "sales_person"] },
    { key: "category", label: "Product category", names: ["category", "product_category", "product_group", "product_line"] },
    { key: "region", label: "Region", names: ["region", "territory", "area", "market"] },
    { key: "tier", label: "Customer tier", names: ["tier", "customer_tier", "segment", "customer_segment"] },
    { key: "invoice_no", label: "Invoice number", names: ["invoice_no", "invoice_number", "invoice_id", "invoice"] },
    { key: "line_no", label: "Line number", names: ["line_no", "line_number", "line", "line_id"] },
  ];

  const plain = (name) => name.trim().toLowerCase().replace(/%/g, " pct").replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");

  function guess(columns) {
    const known = columns.map(plain), map = {};
    for (const field of FIELDS) {
      const found = field.names.map((n) => known.indexOf(n)).find((i) => i >= 0);
      if (found !== undefined) map[field.key] = found;
    }
    return map;
  }

  /* Which checks the matched columns allow, and what each missing one needs. */
  function checks(map, limit) {
    const has = (key) => map[key] !== undefined;
    return {
      drift: { ok: has("contract_price") || (has("list_price") && has("contract_discount")), needs: "a contract price, or a list price and contract discount" },
      unauth: { ok: (has("discount") || has("net_amount")) && (has("limit") || limit > 0), needs: "the extra discount and the rep's limit" },
      rebate: { ok: has("rebate") && has("rebate_pct"), needs: "the rebate paid and the contract rebate rate" },
      freight: { ok: has("freight_cost") && has("freight_billed"), needs: "the freight cost and the freight billed" },
    };
  }

  /* The pipeline's four raw files, joined into one table. Any other single file is returned as it is. */
  function combine(tables) {
    if (tables.length === 1) return tables[0];
    const find = (...names) => tables.find((t) => names.every((n) => t.columns.map(plain).includes(n)));
    const invoices = find("invoice_no", "invoiced_unit_price");
    if (!invoices) throw new Error("Choose one invoice file, or this project's four raw files together.");
    let { columns, rows } = invoices;
    for (const [table, key] of [[find("customer_id", "contract_discount_pct"), "customer_id"],
      [find("sku", "category"), "sku"], [find("rep_id", "max_discount_pct"), "rep_id"]]) {
      if (!table || table === invoices) continue;
      const at = table.columns.map(plain).indexOf(key), from = columns.map(plain).indexOf(key);
      const extra = table.columns.map((_, i) => i).filter((i) => !columns.map(plain).includes(plain(table.columns[i])));
      const lookup = new Map(table.rows.map((r) => [r[at], extra.map((i) => r[i])]));
      columns = [...columns, ...extra.map((i) => table.columns[i])];
      rows = rows.map((r) => [...r, ...(lookup.get(r[from]) || extra.map(() => ""))]);
    }
    return { columns, rows };
  }

  // ---------- The leakage rules ----------

  function round(x, digits) {
    const scale = 10 ** digits;
    return Math.sign(x) * Math.round(Math.abs(x) * scale + 1e-6) / scale;
  }

  function analyse(table, map, limit = 0) {
    const { rows } = table, can = checks(map, limit);
    const text = (row, key) => (map[key] === undefined ? "" : (row[map[key]] || "").trim());
    const orders = dateOrders(rows.map((r) => r[map.date]));
    // A column of discounts written as 5 rather than 0.05 or 5% is read as percent.
    const scale = {};
    for (const key of ["contract_discount", "discount", "limit", "rebate_pct"]) {
      let whole = false;
      if (map[key] !== undefined) for (const r of rows) if (Math.abs(number(r[map[key]])) > 1) { whole = true; break; }
      scale[key] = whole ? 0.01 : 1;
    }
    const report = { rows: rows.length, used: 0, duplicates: 0, returns: 0, discountsRecalculated: 0,
      unknownFreight: 0, aboveContract: 0, problems: [], orders };
    const accounts = [], reps = [], categories = [], periods = [], index = {};
    const place = (list, id, make) => {
      const key = list.tag + "\u0000" + id;
      if (index[key] === undefined) { index[key] = list.length; list.push(make()); }
      return index[key];
    };
    accounts.tag = "a"; reps.tag = "r"; categories.tag = "c"; periods.tag = "p";
    const seen = new Set(), cube = new Map(), lines = [];
    const numeric = ["quantity", "price", "contract_price", "list_price", "contract_discount", "discount", "limit",
      "rebate", "rebate_pct", "freight_cost", "freight_billed", "unit_cost", "net_amount"].filter((k) => map[k] !== undefined);

    rows.forEach((row, i) => {
      const fail = (key, why) => report.problems.push({ row: i + 2, column: table.columns[map[key]], value: text(row, key), why });
      if (map.invoice_no !== undefined && map.line_no !== undefined) {
        const id = text(row, "invoice_no") + "\u0000" + text(row, "line_no");
        if (seen.has(id)) { report.duplicates++; return; }
        seen.add(id);
      }
      const v = {};
      for (const key of numeric) {
        v[key] = number(row[map[key]]);
        if (Number.isNaN(v[key])) return fail(key, "not a number");
        if (v[key] !== null && scale[key] && !text(row, key).endsWith("%")) v[key] *= scale[key];
      }
      if (!text(row, "customer")) return fail("customer", "missing");
      if (!v.quantity) return fail("quantity", v.quantity === 0 ? "zero" : "missing");
      if (v.price === null) return fail("price", "missing");
      const period = month(row[map.date], orders);
      if (!period) return fail("date", "not a date this page can read");

      const { quantity, price } = v, gross = quantity * price;
      let discount = v.discount ?? null;
      if (discount === null && v.net_amount !== null && v.net_amount !== undefined && gross) {
        discount = round(1 - v.net_amount / gross, 4);
        if (map.discount !== undefined) report.discountsRecalculated++;
      }
      discount = discount ?? 0;
      const net = v.net_amount ?? round(gross * (1 - discount), 2);

      let contract = price;
      if (can.drift.ok) {
        const agreed = map.contract_price !== undefined ? v.contract_price
          : v.list_price === null || v.contract_discount === null ? null : round(v.list_price * (1 - v.contract_discount), 2);
        // One cent either way is rounding between systems, not leakage.
        if (agreed !== null && agreed - price > 0.01 + 1e-9) contract = agreed;
        else if (agreed !== null && price - agreed > 0.01 + 1e-9) report.aboveContract++;
      }
      const drift = quantity * (contract - price);

      let unauth = 0;
      if (can.unauth.ok) {
        const allowed = v.limit ?? limit;
        if (!text(row, "approval") && discount > allowed + 0.0005 + 1e-9) unauth = round(gross * (discount - allowed), 2);
      }

      const paid = v.rebate ?? 0;
      let excess = 0;
      if (can.rebate.ok) {
        const agreed = round(net * (v.rebate_pct ?? 0), 2);
        if (Math.abs(agreed - paid) > 0.01 + 1e-9) excess = paid - agreed;
      }

      let freight = 0, unrecovered = 0;
      if (v.freight_cost !== undefined && v.freight_cost !== null) {
        const included = /incl/i.test(text(row, "freight_terms"));
        const known = v.freight_billed !== undefined && v.freight_billed !== null;
        if (!known && !included && can.freight.ok) report.unknownFreight++;
        unrecovered = known ? v.freight_cost - v.freight_billed : included ? v.freight_cost : 0;
        if (can.freight.ok && !included) freight = unrecovered;
      }
      const revenue = net - paid - unrecovered;
      const margin = map.unit_cost === undefined ? 0 : revenue - quantity * (v.unit_cost ?? 0);

      report.used++;
      if (quantity < 0) report.returns++;
      const customer = text(row, "customer");
      const at = [
        place(accounts, customer, () => ({ id: customer, name: text(row, "customer_name") || customer, tier: text(row, "tier"), region: text(row, "region") })),
        place(reps, text(row, "rep") || "Not given", () => text(row, "rep") || "Not given"),
        place(categories, text(row, "category") || "Not given", () => text(row, "category") || "Not given"),
        place(periods, period, () => period)];
      const key = at.join();
      if (!cube.has(key)) cube.set(key, [...at, ...MEASURES.map(() => 0)]);
      const cell = cube.get(key);
      [quantity * contract, drift, unauth, excess, freight, revenue, margin].forEach((x, m) => { cell[FIRST + m] += x; });
      if (Math.abs(drift) + Math.abs(unauth) + Math.abs(excess) + Math.abs(freight) > 0.005)
        lines.push({ row: i + 2, invoice: text(row, "invoice_no"), line: text(row, "line_no"), customer, rep: text(row, "rep"), drift, unauth, rebate: excess, freight });
    });

    // Put periods in date order, with no month missing between the first and the last.
    const order = [...periods].sort(), all = [];
    for (let p = order[0]; p && p <= order[order.length - 1];) {
      all.push(p);
      const [y, m] = p.split("-").map(Number);
      p = m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, "0")}`;
    }
    const cells = [...cube.values()];
    for (const cell of cells) cell[PERIOD] = all.indexOf(periods[cell[PERIOD]]);
    return { report, lines, data: { accounts: [...accounts], reps: [...reps], categories: [...categories], periods: all, cells,
      checks: Object.fromEntries(Object.entries(can).map(([k, c]) => [k, c.ok])), hasMargin: map.unit_cost !== undefined } };
  }

  /* Recovering `share` of the leakage: the part of sales that could be lost before the gain is gone. */
  function breakEven(total, share) {
    const gain = total.leak * share, margin = total.margin + gain;
    return { gain, loss: gain > 0 && total.margin > 0 ? gain / margin : null };
  }

  // ---------- A made-up sample file ----------

  function sampleCsv() {
    let seed = 42;
    const random = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
    const pick = (list) => list[Math.floor(random() * list.length)];
    const customers = ["Alder Foods", "Birch Hotels", "Cedar Clinics", "Dune Cafes", "Elm Schools", "Fern Offices", "Grove Stores", "Hazel Gyms"]
      .map((name, i) => ({ name, region: ["North", "South"][i % 2], tier: ["Gold", "Silver"][i % 3 ? 1 : 0], discount: i % 3 ? 5 : 10, rebate: i % 3 ? 0 : 2, slips: i === 2 || i === 5 }));
    const products = [["Cleaning", 40], ["Paper", 18], ["Packaging", 25], ["Kitchen", 60]];
    const reps = [["Asha Rao", 5], ["Ben Cole", 5], ["Cara Diaz", 8]];
    const out = [["invoice_no", "line_no", "invoice_date", "customer", "region", "tier", "category", "sales_rep", "discount_limit", "quantity", "list_price", "contract_discount", "unit_price", "unit_cost", "discount", "approval_code", "rebate_paid", "contract_rebate_pct", "freight_cost", "freight_billed"]];
    for (let i = 0; i < 600; i++) {
      const c = pick(customers), [category, list] = pick(products), [rep, cap] = reps[customers.indexOf(c) % 3], quantity = 10 + Math.floor(random() * 90);
      const agreed = round(list * (1 - c.discount / 100), 2), price = c.slips && i > 300 ? round(agreed * 0.95, 2) : agreed;
      const discount = random() < 0.3 ? Math.ceil(random() * (rep === "Ben Cole" ? 16 : 9)) : 0;
      const net = quantity * price * (1 - discount / 100), rebate = round(net * (c.rebate + (random() < 0.08 ? 3 : 0)) / 100, 2);
      const freight = round(15 + random() * 40, 2), day = 1 + Math.floor(random() * 28), mo = 1 + Math.floor(i / 50);
      out.push([`S-${1001 + i}`, 1, `2025-${String(mo).padStart(2, "0")}-${String(day).padStart(2, "0")}`, c.name, c.region, c.tier, category, rep, cap, quantity, list, c.discount, price, round(list * 0.6, 2), discount, discount > cap && random() < 0.3 ? `OK-${i}` : "", rebate, c.rebate, freight, random() < 0.12 ? "0" : freight]);
    }
    out.push([...out[5]]);                       // a repeated line, a bad number and a bad date for the file check to find
    out[40][9] = "ten"; out[90][2] = "2025-02-31";
    return out.map((r) => r.join(",")).join("\n") + "\n";
  }

  /* Text that a spreadsheet could run as a formula is quoted with an apostrophe. */
  function toCsv(rows) {
    const cell = (v) => {
      const t = typeof v === "number" ? String(round(v, 6)) : String(v ?? "").replace(/^([=+\-@\t\r])/, "'$1");
      return /[",\n\r]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
    };
    return rows.map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n";
  }

  const api = { TYPES, ACCOUNT, REP, CATEGORY, PERIOD, FIELDS, totals, select, groupBy, money, percent, parseCsv, number, month,
    dateOrders, guess, checks, combine, analyse, breakEven, sampleCsv, toCsv };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.Engine = api;
})(globalThis);
