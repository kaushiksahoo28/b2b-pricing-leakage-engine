/* The live page: draws a data set, reacts to the controls, and reads the visitor's own file. */
"use strict";
(function () {
  const E = Engine, $ = (id) => document.getElementById(id);
  const esc = (t) => String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const PROJECT = JSON.parse($("project-data").textContent);
  const FILTERS = ["region", "tier", "category", "rep", "from", "to"];
  const TOP = 10;
  const project = { ...PROJECT.data, checks: { drift: true, unauth: true, rebate: true, freight: true }, hasMargin: true };
  const fresh = (data) => ({ data, filters: {}, type: "", sort: "leak", up: false, all: false });
  const views = { project: fresh(project), file: null };
  let tab = "project", waterfallView = "margin", trendView = "rate", scenario = "base", share = 1;
  let loaded = null;                                    // the visitor's file: {name, table, map, result}

  const view = () => views[tab];
  const typeOf = (key) => E.TYPES.find((t) => t.key === key);
  const activeTypes = () => E.TYPES.filter((t) => view().data.checks[t.key]);
  const isQuarter = () => /Q/.test(view().data.periods[0] || "");
  const MONTH = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const periodName = (p) => (/Q/.test(p) ? `${p.slice(5)} ${p.slice(0, 4)}` : `${MONTH[+p.slice(5) - 1]} ${p.slice(0, 4)}`);
  const bar = (color, left, width) => `<i style="--key:var(--${color});left:${Math.max(left, 0)}%;width:${Math.max(width, 0)}%"></i>`;

  // ---------- Controls ----------

  /* Replace a chart. Bars that were already there slide from their old size to the new one. */
  function swap(box, html) {
    const old = [...box.querySelectorAll(".track i")].map((b) => b.style.cssText);
    box.innerHTML = html;
    const bars = [...box.querySelectorAll(".track i")];
    if (!old.length || old.length !== bars.length) return;
    const now = bars.map((b) => b.style.cssText);
    bars.forEach((b, i) => { b.style.cssText = old[i]; });
    box.getBoundingClientRect();
    bars.forEach((b, i) => { b.style.cssText = now[i]; });
  }

  function press(group, value) {
    group.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.value === String(value))));
  }

  function fillFilters() {
    const { data, filters } = view();
    const values = (key) => [...new Set(data.accounts.map((a) => a[key]))].filter(Boolean).sort().map((v) => [v, v]);
    const listed = (list) => list.map((v, i) => [i, v]).sort((a, b) => a[1].localeCompare(b[1]));
    const options = { region: values("region"), tier: values("tier"), category: listed(data.categories), rep: listed(data.reps),
      from: data.periods.map((p, i) => [i, periodName(p)]), to: data.periods.map((p, i) => [i, periodName(p)]) };
    for (const key of FILTERS) {
      const box = document.querySelector(`[data-filter="${key}"]`), time = key === "from" || key === "to";
      box.innerHTML = `<option value="">${key === "from" ? "Start" : key === "to" ? "End" : "All"}</option>`
        + options[key].map(([v, label]) => `<option value="${esc(v)}">${esc(label)}</option>`).join("");
      box.value = filters[key] ?? "";
      box.disabled = !time && options[key].length < 2;
    }
  }

  function setFilter(key, value) {
    const f = view().filters;
    f[key] = value === "" || String(f[key]) === String(value) && (key === "rep" || key === "account") ? undefined : value;
    // Keep the start before the end.
    if (f.from !== undefined && f.to !== undefined && +f.from > +f.to) f[key === "from" ? "to" : "from"] = f[key];
    fillFilters();
    draw();
  }

  // ---------- Drawing ----------

  function draw() {
    const v = view();
    if (!v) return;
    const cells = E.select(v.data, v.filters), total = E.totals(cells);
    $("results").hidden = !cells.length;
    drawChips(v);
    drawAnswer(v, cells, total);
    if (cells.length) {
      drawCards(total);
      drawWaterfall(v, total);
      drawTrend(v, cells);
      drawReps(v);
      drawAccounts(v);
    }
    drawRecovery();
  }

  /* The opening picture: margin flows to the right and each leak leaves it, all drawn to one scale. */
  function drawFlow() {
    const total = E.totals(project.cells), opening = total.margin + total.leak, box = $("flow");
    const width = Math.max(box.clientWidth, 260), band = Math.min(Math.max(width * 0.36, 130), 210), end = band + 74, column = width / E.TYPES.length;
    const size = (amount) => amount / opening * band;
    let bottom = band, streams = "";
    E.TYPES.forEach((t, i) => {                          // the lowest slice leaves first
      const thick = size(total[t.key]), y = bottom - thick / 2, x = column * i + 12 + thick / 2, bend = 26;
      bottom -= thick;
      streams += `<path class="stream" pathLength="1" stroke-width="${thick}" d="M0 ${y}H${Math.max(x - bend, 0)}Q${x} ${y} ${x} ${band + bend}V${end}"/>`;
    });
    const words = (x, side, amount, name) => `<text x="${x}" y="${bottom / 2 - 2}" text-anchor="${side}" class="flow-amount">${E.money(amount)}</text><text x="${x}" y="${bottom / 2 + 18}" text-anchor="${side}">${name}</text>`;
    box.classList.toggle("pouring", !box.innerHTML);     // the opening animation plays once, not on every resize
    box.innerHTML = `<svg viewBox="0 0 ${width} ${end}" height="${end}" role="img" aria-label="${esc(`Of ${E.money(opening)} margin, ${E.money(total.leak)} leaks out and ${E.money(total.margin)} is kept as pocket margin.`)}">`
      + `<path class="band" d="M0 0H${width - 14}L${width} ${bottom / 2}L${width - 14} ${bottom}H0Z"/>${streams}`
      + words(16, "start", opening, "margin if nothing leaked") + words(width - 24, "end", total.margin, "margin kept") + "</svg>"
      + `<div class="outlets">${E.TYPES.map((t) => `<button type="button" data-flow="${t.key}"><b>${E.money(total[t.key])}</b>${t.name}</button>`).join("")}</div>`;
  }

  function drawChips(v) {
    const chips = [];
    if (v.type) chips.push(["type", typeOf(v.type).name]);
    if (v.filters.account !== undefined) chips.push(["account", v.data.accounts[v.filters.account].name]);
    if (v.filters.rep !== undefined) chips.push(["rep", v.data.reps[v.filters.rep]]);
    $("chips").hidden = !chips.length;
    $("chips").innerHTML = chips.map(([key, name]) => `<button type="button" data-clear="${key}" aria-label="Stop showing only ${esc(name)}">${esc(name)} ✕</button>`).join("");
  }

  function drawAnswer(v, cells, total) {
    if (!cells.length) { $("answer").textContent = "No invoices match these filters. Change one, or select Reset."; return; }
    const biggest = activeTypes().map((t) => ({ name: t.name, amount: total[t.key] })).sort((a, b) => b.amount - a.amount)[0];
    const rate = `${E.percent(total.rate, 1)} of ${baseName()}`;
    $("answer").innerHTML = total.leak > 0.5
      ? `<strong>${E.money(total.leak)} leaked</strong>, ${rate}. The biggest source is <strong>${esc(biggest.name.toLowerCase())}</strong>, at ${E.money(biggest.amount)}.`
      : "No leakage found in this view.";
  }

  const baseName = () => (view().data.checks.drift ? "contract revenue" : "invoiced revenue");

  function drawCards(total) {
    const { data } = view(), best = PROJECT.recovery.base, everyone = E.totals(data.cells);
    const cards = [["leaking", "Total leakage", E.money(total.leak), `in ${data.accounts.length === 1 ? "one account" : "the current view"}`],
      ["", "Leakage rate", E.percent(total.rate, 2), Math.abs(everyone.rate - total.rate) < 5e-5 ? `of ${baseName()}` : `of ${baseName()}; ${E.percent(everyone.rate, 2)} overall`],
      data.hasMargin ? ["", "Pocket margin", E.percent(total.marginRate, 2), "of pocket revenue, after leakage"]
        : ["", "Pocket margin", "–", "needs a unit cost column"]];
    if (tab === "project") cards.push(["gain", "Worth recovering", E.money(best.r100.net), "all accounts, after customers react"]);
    else cards.push(["gain", "Accounts leaking", String(E.groupBy(E.select(data, view().filters), E.ACCOUNT).filter((a) => a.leak > 0.5).length), `of ${data.accounts.length} in the file`]);
    $("cards").innerHTML = cards.map(([kind, name, value, note]) =>
      `<div class="${kind}"><dt>${name}</dt><dd class="big">${value}</dd><dd class="muted small">${esc(note)}</dd></div>`).join("");
  }

  function drawWaterfall(v, total) {
    const full = waterfallView === "margin" && v.data.hasMargin;
    $("waterfall-view").hidden = !v.data.hasMargin;
    press($("waterfall-view"), full ? "margin" : "types");
    $("waterfall-note").textContent = full
      ? "Pocket margin is what the distributor keeps after discounts, rebates, freight and the cost of goods. The first bar already allows for contract terms and approved discounts, so every step down is leakage. Select one to follow it through the other charts."
      : "Select a type to follow it through the other charts.";
    const types = activeTypes(), opening = total.margin + total.leak;
    const largest = full ? Math.max(opening, total.margin, 1) : Math.max(...types.map((t) => total[t.key]), 1);
    let level = opening;
    const step = (t) => {
      const amount = total[t.key];
      level -= amount;
      const left = full ? Math.min(level, level + amount) / largest * 100 : 0;
      return `<li><button type="button" class="line${v.type && v.type !== t.key ? " faded" : ""}" data-type="${t.key}" aria-pressed="${v.type === t.key}">`
        + `<span>${t.name}${full ? "" : `<span class="detail">${esc(t.what)}</span>`}</span><span class="track">${bar("leak", left, Math.abs(amount) / largest * 100)}</span>`
        + `<span class="amount">${full ? "−" : ""}${E.money(amount)}</span></button></li>`;
    };
    const end = (name, amount, color) => `<li><div class="line"><span>${name}</span><span class="track">${bar(color, 0, amount / largest * 100)}</span><span class="amount">${E.money(amount)}</span></div></li>`;
    const ordered = full ? types : [...types].sort((a, b) => total[b.key] - total[a.key]);
    swap($("waterfall-chart"), (full ? '<div class="legend"><span style="--key:var(--leak)">Leakage</span><span style="--key:var(--grey)">Margin with no leakage</span><span style="--key:var(--blue)">Pocket margin</span></div>' : "")
      + `<ul class="bars${full ? "" : " gap"}">${full ? end("Margin with no leakage", opening, "grey") : ""}${ordered.map(step).join("")}${full ? end("Pocket margin", total.margin, "blue") : ""}</ul>`);
  }

  function niceStep(largest) {
    const rough = largest / 4 || 1, unit = 10 ** Math.floor(Math.log10(rough));
    return [1, 2, 2.5, 5, 10].map((m) => m * unit).find((s) => s >= rough);
  }

  function drawTrend(v, cells) {
    const key = v.type || "leak", rate = trendView === "rate";
    const from = +(v.filters.from ?? 0), to = +(v.filters.to ?? v.data.periods.length - 1);
    const found = new Map(E.groupBy(cells, E.PERIOD).map((g) => [g.key, g]));
    const points = [];
    for (let p = from; p <= to; p++) {
      const g = found.get(p);
      points.push({ name: periodName(v.data.periods[p]), value: !g ? 0 : rate ? (g.contract ? g[key] / g.contract : 0) : g[key] });
    }
    const show = (x) => (rate ? E.percent(x, 2) : E.money(x));
    $("trend-title").textContent = v.type ? `${typeOf(v.type).name} over time` : "Leakage over time";
    $("trend-note").textContent = `${rate ? `Share of ${baseName()}` : "Amount"} by ${isQuarter() ? "quarter" : "month"}. Point at or tap the line for figures.`;
    press($("trend-view"), trendView);

    const box = $("trend-chart"), width = Math.max(box.clientWidth, 240), height = 250;
    const top = 34, bottom = height - 26, left = 52, right = width - 14;
    const highest = Math.max(...points.map((p) => p.value), 0), lowest = Math.min(...points.map((p) => p.value), 0);
    const step = niceStep(highest - lowest), max = Math.max(Math.ceil(highest / step - 1e-9), 1) * step, min = Math.floor(lowest / step + 1e-9) * step;
    const x = (i) => (points.length === 1 ? (left + right) / 2 : left + (right - left) * i / (points.length - 1));
    const y = (value) => bottom - (bottom - top) * (value - min) / (max - min);
    let grid = "";
    for (let t = min; t <= max + step / 2; t += step) grid += `<line class="grid" x1="${left}" x2="${right}" y1="${y(t)}" y2="${y(t)}"/><text x="${left - 8}" y="${y(t) + 4}" text-anchor="end">${rate ? E.percent(t, step < 0.001 ? 2 : 1) : E.money(t)}</text>`;
    const every = Math.ceil(points.length / Math.max(Math.floor((right - left) / 74), 1));
    const labels = points.map((p, i) => (i % every ? "" : `<text x="${x(i)}" y="${height - 6}" text-anchor="${i === 0 && points.length > 1 ? "start" : x(i) > right - 30 ? "end" : "middle"}">${p.name}</text>`)).join("");
    const first = points[0], last = points[points.length - 1];
    box.innerHTML = `<svg viewBox="0 0 ${width} ${height}" tabindex="0" role="img" aria-label="${esc(`${$("trend-title").textContent}: ${show(first.value)} in ${first.name}, ${show(last.value)} in ${last.name}. Use the arrow keys to read each point.`)}">${grid}${labels}`
      + `<line class="guide" y1="${top}" y2="${bottom}" visibility="hidden"/><path class="area" d="M${x(0)} ${y(Math.max(min, 0))}${points.map((p, i) => `L${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`).join("")}L${x(points.length - 1)} ${y(Math.max(min, 0))}Z"/><path class="path" d="${points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`).join("")}"/>`
      + points.map((p, i) => `<circle class="dot" cx="${x(i)}" cy="${y(p.value)}" r="${points.length > 30 ? 2.5 : 4}"/>`).join("") + `</svg><div class="tip" role="status" hidden></div>`;
    const svg = box.firstChild, tip = box.lastChild, guide = svg.querySelector(".guide");
    let at = points.length - 1;
    const mark = (i) => {
      at = Math.min(Math.max(i, 0), points.length - 1);
      tip.hidden = false;
      tip.textContent = `${points[at].name}: ${show(points[at].value)}`;
      tip.style.left = `${Math.min(Math.max(x(at) - tip.offsetWidth / 2, 0), width - tip.offsetWidth)}px`;
      guide.setAttribute("x1", x(at)); guide.setAttribute("x2", x(at)); guide.setAttribute("visibility", "visible");
    };
    const clear = () => { tip.hidden = true; guide.setAttribute("visibility", "hidden"); };
    const point = (e) => mark(Math.round((e.clientX - svg.getBoundingClientRect().left - left) / (right - left) * (points.length - 1)));
    svg.addEventListener("pointermove", point);
    svg.addEventListener("pointerdown", point);
    svg.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") clear(); });
    svg.addEventListener("blur", clear);
    svg.addEventListener("focus", () => { if (svg.matches(":focus-visible")) mark(at); });
    svg.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); mark(at + (e.key === "ArrowLeft" ? -1 : 1)); }
    });
  }

  function drawReps(v) {
    const key = v.type || (v.data.checks.unauth ? "unauth" : activeTypes()[0].key), type = typeOf(key);
    const reps = E.groupBy(E.select(v.data, v.filters, "rep"), E.REP).sort((a, b) => b.leak - a.leak || a.key - b.key);
    const largest = Math.max(...reps.map((r) => r.leak), 1);
    $("reps-legend").innerHTML = `<span style="--key:var(--leak)">${type.name}</span><span style="--key:var(--grey)">Other leakage</span>`;
    swap($("reps-chart"), reps.map((r) => {
      const first = Math.max(r[key], 0) / largest * 100, chosen = String(v.filters.rep) === String(r.key);
      return `<li><button type="button" class="line${v.filters.rep !== undefined && !chosen ? " faded" : ""}" data-rep="${r.key}" aria-pressed="${chosen}">`
        + `<span>${esc(v.data.reps[r.key])}<span class="detail">${E.money(r[key])} ${type.name.toLowerCase()}</span></span>`
        + `<span class="track">${bar("leak", 0, first)}${bar("grey", first, (r.leak - Math.max(r[key], 0)) / largest * 100)}</span><span class="amount">${E.money(r.leak)}</span></button></li>`;
    }).join(""));
  }

  function accountRows(v) {
    const key = v.type || "leak", rows = E.groupBy(E.select(v.data, v.filters, "account"), E.ACCOUNT)
      .map((g) => ({ ...g, ...v.data.accounts[g.key], key: g.key, amount: g[key], share: g.contract ? g[key] / g.contract : 0 }));
    const by = { name: (a, b) => b.name.localeCompare(a.name), leak: (a, b) => a.amount - b.amount, rate: (a, b) => a.share - b.share }[v.sort];
    return rows.sort((a, b) => (v.up ? by(a, b) : by(b, a)) || a.key - b.key);
  }

  function drawAccounts(v) {
    const rows = accountRows(v), shown = v.all ? rows : rows.slice(0, TOP), largest = Math.max(...rows.map((a) => a.amount), 1);
    const head = (key, label) => `<th scope="col" aria-sort="${v.sort !== key ? "none" : (key === "name") !== v.up ? "ascending" : "descending"}"><button type="button" data-sort="${key}">${label}${v.sort === key ? (v.up ? " ↑" : " ↓") : ""}</button></th>`;
    $("accounts-table").innerHTML = `<table><thead><tr>${head("name", "Account")}${head("leak", v.type ? "This type" : "Leakage")}${head("rate", "Rate")}</tr></thead><tbody>`
      + shown.map((a) => `<tr aria-selected="${String(v.filters.account) === String(a.key)}"><td><button type="button" class="pick" data-account="${a.key}">${esc(a.name)}</button><small>${esc([a.tier, a.region].filter(Boolean).join(", "))}</small><span class="mini"><i style="width:${Math.max(a.amount, 0) / largest * 100}%"></i></span></td><td>${E.money(a.amount)}</td><td>${E.percent(a.share)}</td></tr>`).join("")
      + `</tbody></table>${rows.length > TOP ? `<button type="button" class="more" data-more>${v.all ? `Show the first ${TOP}` : `Show all ${rows.length} accounts`}</button>` : ""}`;
  }

  // ---------- Recovery ----------

  function drawRecovery() {
    const own = tab === "file", lab = $("recovery"), slider = $("share");
    const v = view(), total = own ? E.totals(E.select(v.data, v.filters)) : null;
    lab.hidden = own && !(total.leak > 0.5);
    if (lab.hidden) return;
    $("scenario-box").hidden = own;
    $("project-limits").hidden = own;
    const shares = own ? null : Object.keys(PROJECT.recovery[scenario]).map((k) => +k.slice(1));
    [slider.min, slider.max, slider.step] = own ? [0, 100, 5] : [shares[0], shares[shares.length - 1], shares[1] - shares[0]];
    slider.value = Math.round(share * 100);
    const percent = +slider.value;
    $("share-text").textContent = `${percent}%`;
    slider.setAttribute("aria-valuetext", `${percent}%`);
    $("share-ticks").innerHTML = (own ? [0, 25, 50, 75, 100] : shares).map((s) => `<span>${s}%</span>`).join("");
    const line = (name, amount, color, left, scale, minus) => `<li><div class="line"><span>${name}</span><span class="track">${bar(color, left / scale * 100, amount / scale * 100)}</span><span class="amount">${minus && amount ? "−" : ""}${E.money(amount)}</span></div></li>`;
    if (own) {
      const { gain, loss } = E.breakEven(total, percent / 100);
      $("recovery-lead").textContent = "The leakage in the current view, before customers react to paying more.";
      $("recovery-chart").innerHTML = line("Leakage in this view", total.leak, "grey", 0, total.leak) + line("Recovered", gain, "blue", 0, total.leak);
      $("recovery-text").textContent = loss !== null && v.data.hasMargin
        ? `Break-even: you would still be better off unless customers bought ${E.percent(loss)} less because of it. How they would really react cannot be judged from one file.`
        : "How customers would react cannot be judged from one file, so treat this as the most you could gain.";
      return;
    }
    const r = PROJECT.recovery[scenario][`r${percent}`];
    const scale = Math.max(...Object.values(PROJECT.recovery).flatMap((s) => Object.values(s).map((c) => c.gross)));
    $("recovery-lead").textContent = "Charging customers more costs some volume and some customers. Choose how strongly they react and how much leakage is recovered.";
    $("scenarios").innerHTML = Object.keys(PROJECT.recovery).map((s) => `<button type="button" data-value="${s}">${s[0].toUpperCase()}${s.slice(1)}</button>`).join("");
    press($("scenarios"), scenario);
    swap($("recovery-chart"), line("Leakage recovered", r.gross, "grey", 0, scale)
      + line("Lost to lower volume", r.volume_loss, "slate", r.gross - r.volume_loss, scale, true)
      + line("Lost to churn", r.churn_loss, "slate", r.net, scale, true)
      + line("Net gain", r.net, "blue", 0, scale).replace("<li>", '<li class="total">'));
    const nets = Object.values(PROJECT.recovery).map((s) => s[`r${percent}`].net).sort((a, b) => a - b);
    $("recovery-text").innerHTML = `That is <strong>${E.money(r.net_per_year)} a year</strong>. Across all scenarios, the net gain at this share is ${E.money(nets[0])} to ${E.money(nets[nets.length - 1])}.`;
  }

  // ---------- The visitor's own file ----------

  function say(id, text) { $(id).textContent = text; $(id).hidden = !text; }

  async function open(files) {
    files = [...files];
    if (!files.length) return;
    say("message", "");
    try {
      if (files.some((f) => !/\.(csv|txt|tsv)$/i.test(f.name))) throw new Error("This page reads CSV files. In Excel, use Save As and choose CSV.");
      if (files.reduce((s, f) => s + f.size, 0) > 60e6) throw new Error("That is over 60 MB, which is too large to check in a browser.");
      const texts = await Promise.all(files.map((f) => f.text()));
      load(files.map((f) => f.name).join(", "), texts);
    } catch (err) { say("message", err.message); }
  }

  function load(name, texts) {
    const table = E.combine(texts.map(E.parseCsv));
    if (!table.rows.length) throw new Error("No rows were found under the header line.");
    loaded = { name, table, map: E.guess(table.columns), result: null };
    views.file = null;
    $("limit").value = "";
    $("columns").open = E.FIELDS.some((f) => f.need && loaded.map[f.key] === undefined);
    drawMatch();
    showTab("file");
    $("match-title").focus();
  }

  const limit = () => Math.max(+$("limit").value || 0, 0) / 100;

  function drawMatch() {
    const { table, map, name } = loaded, missing = E.FIELDS.filter((f) => f.need && map[f.key] === undefined);
    $("match-title").textContent = name;
    $("match-lead").textContent = `${table.rows.length.toLocaleString("en-US")} rows. ${Object.keys(map).length} columns recognised. ${missing.length ? "Match the ones marked below to go on." : "Here is what can be checked."}`;
    const can = E.checks(map, limit());
    $("check-list").innerHTML = E.TYPES.map((t) => `<li><span class="tag${can[t.key].ok ? " on" : ""}">${can[t.key].ok ? "Will be checked" : "Not possible"}</span><b>${t.name}</b><span class="muted small">${can[t.key].ok ? esc(t.what) : `Needs ${esc(can[t.key].needs)}.`}</span></li>`).join("");
    $("limit-box").hidden = map.limit !== undefined || (map.discount === undefined && map.net_amount === undefined);
    $("column-list").innerHTML = E.FIELDS.map((f) => `<label class="${f.need && map[f.key] === undefined ? "missing" : ""}">${f.label}${f.need ? " (needed)" : ""}<select data-field="${f.key}"><option value="">Not in this file</option>${table.columns.map((c, i) => `<option value="${i}"${map[f.key] === i ? " selected" : ""}>${esc(c)}</option>`).join("")}</select></label>`).join("");
    const none = !Object.values(can).some((c) => c.ok);
    $("run").disabled = missing.length > 0 || none;
    say("match-message", missing.length ? `Still needed: ${missing.map((f) => f.label.toLowerCase()).join(", ")}.` : none ? "None of the four checks can run with these columns." : "");
  }

  function run() {
    const result = E.analyse(loaded.table, loaded.map, limit());
    if (!result.report.used) {
      const p = result.report.problems[0];
      say("match-message", `No row could be used. The first problem is in row ${p.row}, column ${p.column}: "${p.value}" is ${p.why}.`);
      $("columns").open = true;
      return;
    }
    loaded.result = result;
    views.file = fresh(result.data);
    drawReport();
    showTab("file");
    $("report-title").focus();
  }

  function drawReport() {
    const { report: r, lines } = loaded.result, count = (n) => n.toLocaleString("en-US");
    const facts = [[r.duplicates, "repeated line(s) removed"], [r.problems.length, "row(s) left out because a value could not be read"], [r.returns, "return(s), kept as credits"],
      [r.discountsRecalculated, "blank discount(s) worked out from the net amount"], [r.unknownFreight, "line(s) with unknown freight, not counted as leakage"],
      [r.aboveContract, "line(s) priced above contract, not counted either way"]].filter(([n]) => n);
    $("report").innerHTML = `<div class="split"><h2 id="report-title" tabindex="-1">${count(r.used)} of ${count(r.rows)} rows checked</h2>`
      + `<div class="row"><button type="button" id="edit-match">Change columns</button><button type="button" id="save-lines"${lines.length ? "" : " disabled"}><svg class="i" aria-hidden="true"><use href="#i-download"/></svg>Leaking lines (${count(lines.length)})</button></div></div>`
      + (facts.length ? `<ul class="limits">${facts.map(([n, text]) => `<li>${count(n)} ${text.replace("(s)", n === 1 ? "" : "s")}</li>`).join("")}</ul>` : "")
      + (r.problems.length ? `<details><summary>See the rows left out</summary><div class="scroll"><table><thead><tr><th>Row</th><th>Column</th><th>Value</th><th>Problem</th></tr></thead><tbody>${r.problems.slice(0, 50).map((p) => `<tr><td>${p.row}</td><td>${esc(p.column)}</td><td>${esc(p.value.slice(0, 60)) || "(blank)"}</td><td>${esc(p.why)}</td></tr>`).join("")}</tbody></table>${r.problems.length > 50 ? "<p class=\"muted small\">Only the first 50 are listed.</p>" : ""}</div></details>` : "");
  }

  function save(name, rows) {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob(["\uFEFF", E.toCsv(rows)], { type: "text/csv" }));
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  // ---------- Tabs and events ----------

  function showTab(name) {
    tab = name;
    for (const t of ["project", "file"]) {
      $(`tab-${t}`).setAttribute("aria-selected", String(t === name));
      $(`tab-${t}`).tabIndex = t === name ? 0 : -1;
    }
    $("file-panel").hidden = name !== "file";
    $("start").hidden = Boolean(loaded);
    $("match").hidden = !loaded || Boolean(views.file);
    $("report").hidden = !views.file;
    $("dash").hidden = !view();
    if (view()) { fillFilters(); draw(); }
  }

  function redraw(selector) {                            // keep the keyboard where it was after a chart is redrawn
    draw();
    const again = selector && document.querySelector(selector);
    if (again) again.focus({ preventScroll: true });
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const v = view(), d = b.dataset;
    if (d.flow) {
      views.project = { ...fresh(project), type: d.flow };
      showTab("project");
      $("waterfall").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
    else if (d.type) { v.type = v.type === d.type ? "" : d.type; redraw(`[data-type="${d.type}"]`); }
    else if (d.rep) { setFilter("rep", d.rep); redraw(`[data-rep="${d.rep}"]`); }
    else if (d.account) { setFilter("account", d.account); redraw(`[data-account="${d.account}"]`); }
    else if (d.sort) { if (v.sort === d.sort) v.up = !v.up; else { v.sort = d.sort; v.up = false; } redraw(`[data-sort="${d.sort}"]`); }
    else if (d.clear) { if (d.clear === "type") v.type = ""; else v.filters[d.clear] = undefined; fillFilters(); draw(); }
    else if ("more" in d) { v.all = !v.all; redraw("[data-more]"); }
    else if (b.parentElement.id === "waterfall-view") { waterfallView = d.value; draw(); }
    else if (b.parentElement.id === "trend-view") { trendView = d.value; draw(); }
    else if (b.parentElement.id === "scenarios") { scenario = d.value; drawRecovery(); document.querySelector(`#scenarios [data-value="${scenario}"]`).focus(); }
    else if (b.id === "edit-match") { views.file = null; drawMatch(); $("columns").open = true; showTab("file"); }
    else if (b.id === "save-lines") save("leaking-lines.csv", [["row", "invoice", "line", "customer", "rep", ...E.TYPES.map((t) => t.name)],
      ...loaded.result.lines.map((l) => [l.row, l.invoice, l.line, l.customer, l.rep, l.drift, l.unauth, l.rebate, l.freight])]);
  });
  document.querySelectorAll("[data-filter]").forEach((box) => box.addEventListener("change", () => setFilter(box.dataset.filter, box.value)));
  $("reset").addEventListener("click", () => { view().filters = {}; view().type = ""; fillFilters(); draw(); });
  $("share").addEventListener("input", () => { share = $("share").value / 100; drawRecovery(); });
  $("save-accounts").addEventListener("click", () => save("accounts-by-leakage.csv", [["account", "tier", "region", "contract revenue", ...E.TYPES.map((t) => t.name), "total leakage", "leakage rate"],
    ...accountRows(view()).map((a) => [a.name, a.tier, a.region, a.contract, a.drift, a.unauth, a.rebate, a.freight, a.leak, a.rate])]));

  const tabs = [$("tab-project"), $("tab-file")];
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => showTab(i ? "file" : "project"));
    t.addEventListener("keydown", (e) => { if (e.key === "ArrowLeft" || e.key === "ArrowRight") { showTab(i ? "project" : "file"); tabs[1 - i].focus(); } });
  });
  $("pick").addEventListener("click", () => $("file").click());
  $("file").addEventListener("change", () => { open($("file").files); $("file").value = ""; });
  $("sample").addEventListener("click", () => load("Made-up sample", [E.sampleCsv()]));
  $("template").addEventListener("click", () => save("invoice-template.csv", E.parseCsv(E.sampleCsv()).rows.slice(0, 2).reduce((all, r) => [...all, r], [E.parseCsv(E.sampleCsv()).columns])));
  $("another").addEventListener("click", () => { loaded = null; views.file = null; showTab("file"); });
  $("run").addEventListener("click", run);
  $("limit").addEventListener("input", drawMatch);
  $("column-list").addEventListener("change", (e) => {
    const key = e.target.dataset.field;
    if (e.target.value === "") delete loaded.map[key]; else loaded.map[key] = +e.target.value;
    drawMatch();
    document.querySelector(`[data-field="${key}"]`).focus();
  });
  const drop = $("drop");
  ["dragover", "dragleave", "drop"].forEach((type) => document.addEventListener(type, (e) => {
    e.preventDefault();                                  // a file dropped beside the box must not replace the page
    drop.classList.toggle("over", type === "dragover" && drop.contains(e.target));
    if (type === "drop" && !$("start").hidden && tab === "file") open(e.dataTransfer.files);
  }));

  function setTheme(name) {
    document.documentElement.dataset.theme = name;
    const next = name === "dark" ? ["sun", "Light"] : ["moon", "Dark"];
    $("theme").innerHTML = `<svg class="i" aria-hidden="true"><use href="#i-${next[0]}"/></svg><span class="txt">${next[1]}</span>`;
    $("theme").setAttribute("aria-label", `Switch to ${next[1].toLowerCase()} mode`);
  }
  let stored = null;
  try { stored = localStorage.getItem("theme"); } catch { /* storage can be switched off */ }
  setTheme(stored || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  $("theme").addEventListener("click", () => {
    const name = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    setTheme(name);
    try { localStorage.setItem("theme", name); } catch { /* keep it for this visit only */ }
  });

  let width = innerWidth;
  addEventListener("resize", () => { if (innerWidth !== width) { width = innerWidth; drawFlow(); draw(); } });
  drawFlow();
  showTab("project");
})();
