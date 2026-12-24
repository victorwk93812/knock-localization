// deck.js: fills the slides from data/results.json, then starts reveal.js.
//
// The final deck. It shares with slides/progress-1 its vendored libraries,
// its photos and its authors file, and loads them from there; the figures
// come from /figures/out/ as before.
//
// Everything here runs before Reveal.initialize, so the fragment order is
// final when reveal reads it and the KaTeX plugin sees the finished TeX.
//
//   {{key}}                 in any text: replaced by results.display[key]
//   <div class="steps" data-figure="plate-layout" data-steps="4">
//                           stack of figure steps, one fragment per step
//   <table data-table="overview|pins|bom|tests|gains">
//                           table copied from the sources by build_numbers.py
//   <svg data-chart="bus">  the bus budget bars
//   <svg data-chart="confusion">
//                           the evaluation of Benchmark 1: knocked zone against
//                           reported zone
//   <svg data-chart="study">
//                           the three decision rules tried on the T7 windows
//   <svg data-chart="false-knock|t10|b1-runs">
//                           one false knock of the idle recording; t10 arrival
//                           times against distance; every Benchmark 1 run
//   <table data-table="b2"> method × split from data/b2/evaluate.json
//   <svg data-chart="b2map">
//                           the plate with the median error at every knock
//                           point (any set of points); empty without a result
//   [data-needs="b2.evaluate"], [data-without="b2.evaluate"] (also b2.live_eval)
//                           kept only when that result exists / does not exist
//                           yet; removed before the numbers are filled in
//   <svg data-chart="b2live|b2hist">
//                           the live evaluation: an arrow from every knock to
//                           its estimate; how many knocks per error
//   <figure class="photo" data-photo="file.jpg" data-what="...">
//                           the photo if ../progress-1/media/photos/file.jpg exists,
//                           a neutral placeholder otherwise; with
//                           data-optional a missing photo is left out
//   <div class="demo-slot" data-video="media/demo.mp4">
//                           a video player if the file exists, nothing otherwise
//   <span data-authors>, <p data-course>
//                           filled from data/authors.local.json if that file
//                           exists (tools/authors.py writes it; git ignores
//                           it); the placeholders stay otherwise
//
// URL switches (used by tools/check_deck.py):
//   ?audit      after start-up, write a JSON report into <pre id="audit">
//   ?at=h,f     jump to slide h with fragment f shown (-1 = none), no transitions

(async () => {
  const params = new URLSearchParams(location.search);
  const FIGURES = "../../figures/out/";
  const SHARED = "../progress-1/";          // vendor/, media/photos/, data/authors.local.json
  const problems = [];

  function fail(message) {
    problems.push(message);
    let bar = document.getElementById("deck-error");
    if (!bar) {
      bar = document.createElement("div");
      bar.id = "deck-error";
      document.body.appendChild(bar);
    }
    bar.textContent = problems[0] + (problems.length > 1 ? ` (+${problems.length - 1} more)` : "");
  }

  async function exists(url) {
    try {
      return (await fetch(url, { method: "HEAD", cache: "no-store" })).ok;
    } catch {
      return false;
    }
  }

  function el(tag, attrs = {}, text) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // ---- numbers ---------------------------------------------------------------
  let results;
  try {
    results = await (await fetch("data/results.json", { cache: "no-store" })).json();
  } catch {
    fail("data/results.json did not load: serve the deck over HTTP and run tools/build_numbers.py");
    results = { display: {}, tables: {}, tests: {}, calc: {} };
  }
  const display = results.display;
  const missing = new Set();
  const slides = document.querySelector(".reveal .slides");

  // ---- results that may not exist yet (Benchmark 2) -------------------------
  const have = {
    "b2.evaluate": Boolean(results.b2 && results.b2.evaluate),
    "b2.live_eval": Boolean(results.b2 && results.b2.live_eval),
  };
  for (const node of slides.querySelectorAll("[data-needs]")) {
    if (!have[node.dataset.needs]) node.remove();
  }
  for (const node of slides.querySelectorAll("[data-without]")) {
    if (have[node.dataset.without]) node.remove();
  }

  const pattern = /\{\{([\w.]+)\}\}/g;
  const walker = document.createTreeWalker(slides, NodeFilter.SHOW_TEXT);
  const textNodes = [];
  while (walker.nextNode()) textNodes.push(walker.currentNode);
  for (const node of textNodes) {
    if (!node.nodeValue.includes("{{")) continue;
    node.nodeValue = node.nodeValue.replace(pattern, (_, key) => {
      if (key in display) return display[key];
      missing.add(key);
      return `[missing ${key}]`;
    });
  }
  if (missing.size) fail(`numbers missing from results.json: ${[...missing].join(", ")}`);

  // ---- authors and course --------------------------------------------------------
  // Optional and local: without the file the placeholders stay, and that is
  // the public build, not a fault.
  let named = null;
  try {
    const answer = await fetch(SHARED + "data/authors.local.json", { cache: "no-store" });
    if (answer.ok) named = await answer.json();
  } catch {
    named = null;
  }
  if (named) {
    const names = (named.authors || []).filter(Boolean);
    if (names.length) {
      for (const node of slides.querySelectorAll("[data-authors]")) node.textContent = names.join(" · ");
    }
    if (named.course) {
      for (const node of slides.querySelectorAll("[data-course]")) node.textContent = named.course;
    }
  }

  // ---- tables ----------------------------------------------------------------
  function fillTable(table, head, rows) {
    const thead = table.createTHead().insertRow();
    for (const h of head) thead.appendChild(el("th", {}, h));
    const body = table.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const cell of row) {
        const td = tr.insertCell();
        if (cell instanceof Node) td.appendChild(cell);
        else td.textContent = cell;
      }
    }
  }

  const chipWord = { pass: "pass", run: "run", part: "partly", todo: "open", fail: "not met" };
  const chipClass = { pass: "pass", run: "part", part: "part", todo: "todo", fail: "todo" };
  const tables = results.tables || {};
  for (const table of slides.querySelectorAll("table[data-table]")) {
    const kind = table.dataset.table;
    const part = table.dataset.part; // "1/2" = first half of the rows
    const slice = (rows) => {
      if (!part) return rows;
      const [k, n] = part.split("/").map(Number);
      const size = Math.ceil(rows.length / n);
      return rows.slice((k - 1) * size, k * size);
    };
    if (kind === "overview" && tables.overview) {
      fillTable(table, tables.overview[0], tables.overview.slice(1));
    } else if (kind === "pins" && tables.pins) {
      fillTable(table, ["Function", "MCU pins", "Board net"], tables.pins.map((p) => [p.function, p.pins, p.net]));
    } else if (kind === "bom" && tables.bom) {
      fillTable(table, ["Item", "Quantity"], slice(tables.bom).map((b) => [b.item, b.qty]));
    } else if (kind === "tests" && tables.tests) {
      fillTable(table, ["", "Test", "Status"], slice(tables.tests).map((t) => {
        const status = results.tests[t.id];
        const cell = el("span");
        cell.appendChild(el("span", { class: `chip ${chipClass[status.state]}` }, chipWord[status.state]));
        cell.appendChild(document.createTextNode(" " + status.text));
        return [t.id, t.name, cell];
      }));
    } else if (kind === "gains" && tables.gains) {
      // One column per sensor; a gain that differs from the row above it is marked.
      fillTable(table, ["", ...tables.gains.sensors], tables.gains.rows.map((row) => [
        row.label,
        ...row.values.map((value, i) => (row.changed[i] ? el("b", { class: "changed" }, value) : value)),
      ]));
    } else if (kind === "b2" && results.b2 && results.b2.evaluate) {
      // method × split: median (90th percentile) in cm
      const ev = results.b2.evaluate, splits = Object.keys(ev.splits), view = results.b2_view;
      const key = "leave-points-out";
      fillTable(table, ["Method", ...view.split_labels], view.methods.map((m) => [m, ...splits.map((sp) => {
        const e = ev.splits[sp].methods[m];
        return !e || e.median_cm === null ? "–" : `${e.median_cm.toFixed(2)} (${e.p90_cm.toFixed(1)})`;
      })]));
      for (const row of table.rows) row.cells[splits.indexOf(key) + 1].classList.add("key-col");
      table.rows[1 + view.methods.indexOf(view.best_leave_points_out)]?.classList.add("best");
    } else {
      fail(`table "${kind}" is not in results.json`);
    }
  }

  // ---- bus budget bars ---------------------------------------------------------
  // One measure (share of what the bus can carry), one hue; the bar that does
  // not fit is the accent. Values are labelled directly, in text ink.
  for (const svg of slides.querySelectorAll("svg[data-chart='bus']")) {
    const c = results.calc;
    if (!c.bus_payload_pct) { fail("bus budget values are not in results.json"); continue; }
    const rows = [
      { label: "Sensor data alone, 400 Hz", note: "computed", pct: c.bus_payload_pct },
      { label: "Readout round, share of the 20 ms period", note: "measured, t04", pct: c.loop_avg_pct_of_period },
      { label: "Sensor data alone, 800 Hz", note: "computed", pct: c.bus_payload_pct_800hz, over: true },
    ];
    const NS = "http://www.w3.org/2000/svg";
    const W = 900, x0 = 0, full = 700, rowH = 92, top = 8;
    svg.setAttribute("viewBox", `0 0 ${W} ${top + rows.length * rowH + 44}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Share of the 400 kHz bus used: " + rows.map((r) => `${r.label}: ${r.pct.toFixed(0)} %`).join("; "));
    const add = (tag, attrs, text) => {
      const node = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
      if (text !== undefined) node.textContent = text;
      svg.appendChild(node);
      return node;
    };
    rows.forEach((row, i) => {
      const y = top + i * rowH;
      // value, label and source on one line above the bar: nothing sits on
      // the 100 % line
      add("text", { x: x0, y: y + 24, "font-weight": 600 }, `${row.pct.toFixed(0)} %`);
      const label = add("text", { x: x0 + 76, y: y + 24 }, row.label);
      const note = document.createElementNS(NS, "tspan");
      note.setAttribute("class", "lbl-2");
      note.textContent = `\u00a0\u00a0·\u00a0\u00a0${row.note}`;
      label.appendChild(note);
      const w = full * row.pct / 100;
      // flat at the baseline, 4 px radius at the data end
      const bar = add("path", {
        class: row.over ? "bar over" : "bar",
        d: `M${x0},${y + 38} h${w - 4} a4,4 0 0 1 4,4 v16 a4,4 0 0 1 -4,4 h${-(w - 4)} z`,
      });
      bar.appendChild(document.createElementNS(NS, "title")).textContent = `${row.label}: ${row.pct.toFixed(1)} %`;
    });
    const yAxis = top + rows.length * rowH - 16;
    add("line", { class: "axis", x1: x0, y1: top + 34, x2: x0, y2: yAxis });
    add("line", { class: "limit", x1: x0 + full, y1: top + 34, x2: x0 + full, y2: yAxis });
    add("text", { x: x0 + full, y: yAxis + 30, "text-anchor": "end", class: "lbl-2" }, "100 % = all a 400 kHz bus carries");
  }

  // ---- Benchmark 1: knocked zone against reported zone ---------------------------
  // One hue for the counts on the diagonal; a count off the diagonal and the
  // "not sure" column are the accent. Every count is written in its cell.
  const NS = "http://www.w3.org/2000/svg";
  const svgAdder = (svg) => (tag, attrs, text) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    svg.appendChild(node);
    return node;
  };
  for (const svg of slides.querySelectorAll("svg[data-chart='confusion']")) {
    const ev = results.eval;
    if (!ev || !ev.confusion) { fail("the evaluation of Benchmark 1 is not in results.json"); continue; }
    const add = svgAdder(svg);
    const cell = 48, gap = 4, left = 96, top = 70, n = 9;
    const xOf = (j) => left + j * (cell + gap);
    const yOf = (k) => top + k * (cell + gap);
    const xUnsure = xOf(n) + 16, xRight = xUnsure + cell + 18;
    const W = xRight + 84, H = yOf(n) + 6;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label",
      `Knocked zone against reported zone: ${ev.correct} of ${ev.knocks} right, ${ev.uncertain} not sure, ${ev.wrong} wrong`);
    add("text", { x: left + (n * (cell + gap) - gap) / 2, y: 24, "text-anchor": "middle", class: "lbl-2" }, "reported zone");
    add("text", { x: 0, y: 56, class: "lbl-2" }, "knocked");
    add("text", { x: xUnsure + cell / 2, y: 24, "text-anchor": "middle", class: "lbl-2" }, "not sure");
    add("text", { x: xRight, y: 56, class: "lbl-2" }, "right");
    for (let j = 0; j < n; j++) add("text", { x: xOf(j) + cell / 2, y: 56, "text-anchor": "middle" }, String(j));
    add("text", { x: xUnsure + cell / 2, y: 56, "text-anchor": "middle" }, "?");
    for (let k = 0; k < n; k++) {
      const yMid = yOf(k) + cell / 2 + 8;
      add("text", { x: left - 16, y: yMid, "text-anchor": "end" }, String(k));
      for (let j = 0; j <= n; j++) {
        const unsure = j === n;
        const count = unsure ? ev.uncertain_by_zone[k] : ev.confusion[k][j];
        const kind = count === 0 ? "empty" : unsure || j !== k ? "miss" : "hit";
        const x = unsure ? xUnsure : xOf(j);
        add("rect", { x, y: yOf(k), width: cell, height: cell, rx: 4, class: `cm ${kind}` });
        if (count) add("text", { x: x + cell / 2, y: yMid, "text-anchor": "middle", class: `cm-n ${kind}` }, String(count));
      }
      add("text", { x: xRight, y: yMid, class: ev.confusion[k][k] < ev.per_zone ? "" : "lbl-2" },
        `${ev.confusion[k][k]} of ${ev.per_zone}`);
    }
  }

  // ---- the study of the T7 windows: three rules, share of knocks named right ------
  for (const svg of slides.querySelectorAll("svg[data-chart='study']")) {
    const study = (results.manual || {}).feature_study;
    const share = ((results.calc || {}).study || {}).share;
    if (!study || !share) { fail("the study of the T7 windows is not in results.json"); continue; }
    const add = svgAdder(svg);
    const ms = results.calc.study.early_window_ms;
    const rows = [
      { key: "peak_whole_window", label: "Largest peak in the whole window", note: "the default feature" },
      { key: "energy_whole_window", label: "Largest energy in the whole window", note: "sum of squares" },
      { key: "energy_first_4_samples", label: `Largest energy in the first ${ms.toFixed(0)} ms`, note: "the early RMS, switched off by default", best: true },
    ];
    const W = 820, full = 700, rowH = 100, top = 8;
    svg.setAttribute("viewBox", `0 0 ${W} ${top + rows.length * rowH + 44}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `Knocks named right, of ${study.knocks}: ` +
      rows.map((r) => `${r.label}: ${study.correct[r.key]}`).join("; "));
    rows.forEach((row, i) => {
      const y = top + i * rowH;
      const pct = 100 * share[row.key];
      add("text", { x: 0, y: y + 24, "font-weight": 600 }, `${pct.toFixed(1)} %`);
      const label = add("text", { x: 104, y: y + 24 }, row.label);
      const note = document.createElementNS(NS, "tspan");
      note.setAttribute("class", "lbl-2");
      note.textContent = `\u00a0\u00a0·\u00a0\u00a0${study.correct[row.key]} of ${study.knocks}`;
      label.appendChild(note);
      const w = full * pct / 100;
      const bar = add("path", {
        class: row.best ? "bar over" : "bar",
        d: `M0,${y + 38} h${w - 4} a4,4 0 0 1 4,4 v20 a4,4 0 0 1 -4,4 h${-(w - 4)} z`,
      });
      bar.appendChild(document.createElementNS(NS, "title")).textContent = `${row.label} (${row.note}): ${pct.toFixed(1)} %`;
    });
    const yAxis = top + rows.length * rowH - 12;
    add("line", { class: "axis", x1: 0, y1: top + 34, x2: 0, y2: yAxis });
    add("line", { class: "limit", x1: full, y1: top + 34, x2: full, y2: yAxis });
    add("text", { x: full, y: yAxis + 30, "text-anchor": "end", class: "lbl-2" }, `100 % = all ${study.knocks} knocks`);
  }

  // ---- one false knock of the idle recording, 18 December 2026 ---------------
  // Four panels, one per piezo channel: deviation from rest in counts over the
  // 1100 frames of the window. The burst is shaded; the dashed lines are the
  // trigger level (60 counts). Text in viewBox units of 22, as everywhere.
  for (const svg of slides.querySelectorAll("svg[data-chart='false-knock']")) {
    const idle = (results.final || {}).idle;
    if (!idle || !idle.series) { fail("the idle recording is not in results.json"); continue; }
    const add = svgAdder(svg);
    const W = 960, left = 150, right = 12, panel = 112, gap = 14, top = 6, clip = 200;
    const n = idle.series.length, first = -100;
    const xOf = (i) => left + (W - left - right) * i / (n - 1);
    const H = top + 4 * (panel + gap) + 40;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `Knock ${display["idle.knock"]} of the idle recording: four piezo channels, quiet, then a burst of ${display["idle.burst_ms"]} ms, then quiet`);
    const b0 = idle.burst_first_sample - first, b1 = idle.burst_last_sample - first;
    const thr = Number(display["pz.trig_counts"]);
    for (let c = 0; c < 4; c++) {
      const y0 = top + c * (panel + gap), mid = y0 + panel / 2;
      const yOf = (v) => mid - (panel / 2) * Math.max(-clip, Math.min(clip, v)) / clip;
      add("rect", { x: left, y: y0, width: W - left - right, height: panel, class: "fk-bg" });
      add("rect", { x: xOf(b0), y: y0, width: xOf(b1) - xOf(b0), height: panel, class: "fk-burst" });
      for (const v of [thr, -thr]) add("line", { x1: left, x2: W - right, y1: yOf(v), y2: yOf(v), class: "limit" });
      add("line", { x1: left, x2: W - right, y1: mid, y2: mid, class: "axis" });
      const pts = idle.series.map((row, i) => `${xOf(i).toFixed(1)},${yOf(row[c]).toFixed(1)}`).join(" ");
      add("polyline", { points: pts, class: "fk-trace" });
      const fired = `P${c}` === idle.source;
      add("text", { x: 0, y: mid - 4, "font-weight": 600, class: fired ? "accent-ink" : "" }, `P${c}`);
      add("text", { x: 0, y: mid + 22, class: "lbl-2" }, fired ? "fired" : `±${clip}`);
    }
    const yAxis = top + 4 * (panel + gap) - gap;
    add("line", { x1: xOf(-first), x2: xOf(-first), y1: top, y2: yAxis, class: "fk-trigger" });
    for (const ms of [-1, 0, 2, 4, 6, 8, 10]) {
      const i = ms * 100 - first;
      add("text", { x: xOf(Math.min(i, n - 1)), y: yAxis + 30, "text-anchor": ms === 10 ? "end" : "middle", class: "lbl-2" }, ms === 10 ? "10 ms" : String(ms));
    }
  }

  // ---- t10 on the plate: onset time against distance ------------------------
  for (const svg of slides.querySelectorAll("svg[data-chart='t10']")) {
    const t = (results.final || {}).t10, raw = results.t10;
    if (!t || !raw) { fail("t10 is not in results.json"); continue; }
    const add = svgAdder(svg);
    const W = 820, H = 560, left = 96, bottom = 64, topPad = 16, rightPad = 20;
    const xMax = 25, yMin = -200, yMax = 800;
    const xOf = (d) => left + (W - left - rightPad) * d / xMax;
    const yOf = (v) => H - bottom - (H - bottom - topPad) * (v - yMin) / (yMax - yMin);
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `Onset time against distance for ${raw.knocks.length} knocks; speed ${display["t10.v_min"]} to ${display["t10.v_max"]} m/s`);
    for (const v of [-200, 0, 200, 400, 600, 800]) {
      add("line", { x1: left, x2: W - rightPad, y1: yOf(v), y2: yOf(v), class: v === 0 ? "axis" : "grid" });
      add("text", { x: left - 12, y: yOf(v) + 8, "text-anchor": "end", class: "lbl-2" }, v === 800 ? "µs" : String(v).replace("-", "−"));
    }
    for (const d of [0, 5, 10, 15, 20, 25]) {
      add("text", { x: xOf(d), y: H - bottom + 32, "text-anchor": "middle", class: "lbl-2" }, String(d));
    }
    add("text", { x: W - rightPad, y: H - 6, "text-anchor": "end", class: "lbl-2" }, "distance from the knock, cm");
    for (const k of t.knocks) {
      add("line", { x1: xOf(0), x2: xOf(xMax), y1: yOf(k.intercept_us), y2: yOf(k.intercept_us + k.slope_us_per_cm * xMax), class: "t10-fit" });
    }
    raw.knocks.forEach((k) => k.onset_us.forEach((v, c) => {
      add("circle", { cx: xOf(t.distances_cm[c]), cy: yOf(v), r: 6, class: "t10-dot" });
    }));
    t.distances_cm.forEach((d, c) => {
      const ys = raw.knocks.map((k) => k.onset_us[c]);
      add("text", { x: xOf(d) + (c === 1 ? -14 : 14), y: yOf(Math.max(...ys)) - 14, "text-anchor": c === 1 ? "end" : "start", "font-weight": 600 }, `P${c}`);
    });
  }

  // ---- Benchmark 1: every evaluation side by side ---------------------------
  for (const svg of slides.querySelectorAll("svg[data-chart='b1-runs']")) {
    const runs = (results.final || {}).b1_runs;
    if (!runs) { fail("the Benchmark 1 runs are not in results.json"); continue; }
    const add = svgAdder(svg);
    const W = 1060, left = 330, full = 500, rowH = 62, top = 44;
    const H = top + runs.length * rowH + 50;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", runs.map((r) => `${r.label}: ${r.correct} of ${r.knocks}`).join("; "));
    let lx = left;
    for (const [name, cls] of [["right", "seg-right"], ["not sure", "seg-unsure"], ["wrong", "seg-wrong"]]) {
      add("rect", { x: lx, y: 8, width: 22, height: 22, class: cls });
      add("text", { x: lx + 30, y: 27, class: "lbl-2" }, name);
      lx += name.length * 12 + 70;
    }
    add("text", { x: left + full + 120, y: 27, class: "lbl-2" }, `of ${runs[0].knocks}`);
    runs.forEach((r, i) => {
      const y = top + i * rowH;
      add("text", { x: 0, y: y + 30 }, r.label);
      add("text", { x: 0, y: y + 54, class: "lbl-2" }, `person ${r.who}, ${r.where}`);
      let x = left;
      for (const [key, cls] of [["correct", "seg-right"], ["uncertain", "seg-unsure"], ["wrong", "seg-wrong"]]) {
        const w = full * r[key] / r.knocks;
        if (w > 0) add("rect", { x, y: y + 12, width: w, height: 30, class: cls });
        x += w;
      }
      add("text", { x: left + full + 14, y: y + 36, "font-weight": 600 }, `${r.pct.toFixed(1)} %`);
      add("text", { x: left + full + 120, y: y + 36, class: "lbl-2" }, `${r.correct} / ${r.uncertain} / ${r.wrong}`);
    });
    const x95 = left + full * 0.95, yEnd = top + runs.length * rowH;
    add("line", { x1: x95, x2: x95, y1: top, y2: yEnd, class: "limit" });
    add("text", { x: x95, y: yEnd + 34, "text-anchor": "middle", class: "lbl-2" }, "95 % target");
  }

  // ---- Benchmark 2: median error at every knock point -------------------------
  // Two hues meet at the 2 cm target: teal up to it, coral beyond, darker =
  // further away. The number is printed on every mark, so colour is never
  // alone. A mark becomes a flat pill where a neighbour is close; two numbers that would
  // touch are reported as a problem of the deck.
  for (const svg of slides.querySelectorAll("svg[data-chart='b2map']")) {
    const add = svgAdder(svg);
    const map = have["b2.evaluate"] ? results.b2.evaluate.error_map : null;
    const PX = 25.8, PLATE = [30, 20], target = Number(display["design.b2_target_cm"]);
    const W = PLATE[0] * PX + 6, HP = PLATE[1] * PX + 6;
    const xOf = (x) => W / 2 + x * PX, yOf = (y) => HP / 2 - y * PX;
    svg.setAttribute("viewBox", `0 0 ${W} ${HP + 48}`);
    svg.setAttribute("role", "img");
    add("rect", { x: 3, y: 3, width: W - 6, height: HP - 6, rx: 4, class: map ? "map-plate" : "map-plate empty" });
    // the accelerometers sit at the centres of the 3 × 3 cells
    const box = (x, y, side) => add("rect", { x: x - side / 2, y: y - side / 2, width: side, height: side, class: "map-accel" });
    for (const i of [-1, 0, 1]) for (const j of [-1, 0, 1]) box(xOf(i * PLATE[0] / 3), yOf(j * PLATE[1] / 3), 54);
    const yKey = HP + 30;
    if (!map) {
      svg.setAttribute("aria-label", "The plate with its nine accelerometers; no result yet");
      add("text", { x: W / 2, y: yOf(3.33) + 8, "text-anchor": "middle", "font-weight": 600, class: "accent-ink" }, "Not imported yet: median error at every knock point");
    } else {
      const bins = [target / 2, target, 2 * target, 3 * target, Infinity];
      const label = (v) => (v === null ? "–" : v.toFixed(1));
      const binOf = (v) => bins.findIndex((top) => Number(label(v)) <= top);   // the colour of the number that is printed
      const width = (p) => 6 + 11 * label(p.median_cm).length;
      svg.setAttribute("aria-label", `Median error of ${map.method} at ${map.points.length} knock points, cm: ` +
        map.points.map((p) => `(${p.x_cm}, ${p.y_cm}) ${label(p.median_cm)}`).join("; "));
      const near = map.points.map((p, i) => Math.min(...map.points.map((q, j) => (i === j ? Infinity : Math.hypot(p.x_cm - q.x_cm, p.y_cm - q.y_cm)))));
      map.points.forEach((p, i) => {
        const r = PX * Math.min(0.98, 0.47 * near[i]);
        const half = Math.max(r, width(p) / 2 + 2);
        const mark = add("rect", { x: xOf(p.x_cm) - half, y: yOf(p.y_cm) - r, width: 2 * half, height: 2 * r, rx: r, class: p.median_cm === null ? "map-none" : `map-b${binOf(p.median_cm)}` });
        mark.appendChild(document.createElementNS(NS, "title")).textContent =
          `(${p.x_cm}, ${p.y_cm}) cm: ${label(p.median_cm)} cm, ${p.knocks} knocks, ${p.no_estimate} without an estimate`;
      });
      const boxes = map.points.map((p) => ({ p, x: xOf(p.x_cm), y: yOf(p.y_cm), w: width(p) }));
      boxes.forEach((a, i) => {
        add("text", { x: a.x, y: a.y + 8, "text-anchor": "middle", class: "map-n" }, label(a.p.median_cm));
        for (const b of boxes.slice(i + 1)) {
          if (Math.abs(a.x - b.x) < (a.w + b.w) / 2 && Math.abs(a.y - b.y) < 20) {
            fail(`error map: the numbers at (${a.p.x_cm}, ${a.p.y_cm}) and (${b.p.x_cm}, ${b.p.y_cm}) overlap`);
          }
        }
      });
      let x = 3;
      const names = [`≤ ${bins[0]}`, `≤ ${target} cm`, `≤ ${bins[2]}`, `≤ ${bins[3]}`, `> ${bins[3]} cm`];
      names.forEach((name, k) => {
        add("circle", { cx: x + 11, cy: yKey - 8, r: 11, class: `map-b${k}` });
        add("text", { x: x + 28, y: yKey, class: "lbl-2" }, name);
        x += 28 + 12 * name.length + 16;
        if (k === 1) {   // the target, between the two hues
          add("line", { x1: x - 2, x2: x - 2, y1: yKey - 24, y2: yKey + 8, class: "limit" });
          x += 14;
        }
      });
    }
    box(W - 172, yKey - 8, 22);
    add("text", { x: W - 154, y: yKey, class: "lbl-2" }, "accelerometer");
  }

  // ---- Benchmark 2 live: every knock and its estimate, and the errors ----------
  // The same two hues as the error map: teal within the target, coral beyond.
  // Without a result data-needs has removed both charts.
  const live = have["b2.live_eval"] ? results.b2.live_eval : null;
  for (const svg of slides.querySelectorAll("svg[data-chart='b2live']")) {
    const add = svgAdder(svg);
    const PX = 30, PLATE = [30, 20], W = PLATE[0] * PX + 6, HP = PLATE[1] * PX + 6;
    const xOf = (x) => W / 2 + x * PX, yOf = (y) => HP / 2 - y * PX;
    svg.setAttribute("viewBox", `0 0 ${W} ${HP + 44}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `${live.trials.length} knocks: an arrow from the point knocked to the estimate; median error ${display["b2l.median"]} cm`);
    add("rect", { x: 3, y: 3, width: W - 6, height: HP - 6, rx: 4, class: "map-plate" });
    const box = (x, y, side) => add("rect", { x: x - side / 2, y: y - side / 2, width: side, height: side, class: "map-accel" });
    for (const i of [-1, 0, 1]) for (const j of [-1, 0, 1]) box(xOf(i * PLATE[0] / 3), yOf(j * PLATE[1] / 3), 46);
    const kind = (t) => (t.error_cm <= live.score.target_cm ? "in" : "out");
    const arrow = (x1, y1, x2, y2, cls) => {
      const len = Math.hypot(x2 - x1, y2 - y1), head = Math.min(11, len);
      if (!len) return null;
      const ux = (x2 - x1) / len, uy = (y2 - y1) / len, bx = x2 - ux * head, by = y2 - uy * head, w = head * 0.5;
      add("line", { x1, y1, x2: bx, y2: by, class: `live-${cls}` });
      return add("path", { d: `M${x2},${y2} L${bx - uy * w},${by + ux * w} L${bx + uy * w},${by - ux * w} z`, class: `live-${cls}` });
    };
    for (const t of live.trials) {
      if (t.error_cm === null) continue;
      const tip = arrow(xOf(t.x_cm), yOf(t.y_cm), xOf(t.est_x_cm), yOf(t.est_y_cm), kind(t));
      if (tip) tip.appendChild(document.createElementNS(NS, "title")).textContent = `(${t.x_cm}, ${t.y_cm}) cm: ${t.error_cm.toFixed(1)} cm off`;
    }
    for (const t of live.trials) add("circle", { cx: xOf(t.x_cm), cy: yOf(t.y_cm), r: 5, class: "live-point" });
    const y = HP + 30;
    add("circle", { cx: 10, cy: y - 8, r: 5, class: "live-point" });
    add("text", { x: 24, y, class: "lbl-2" }, "knocked");
    arrow(136, y - 8, 180, y - 8, "in");
    add("text", { x: 190, y, class: "lbl-2" }, `estimate, up to ${live.score.target_cm} cm off`);
    arrow(476, y - 8, 520, y - 8, "out");
    add("text", { x: 530, y, class: "lbl-2" }, "further off");
    box(W - 172, y - 8, 22);
    add("text", { x: W - 154, y, class: "lbl-2" }, "accelerometer");
  }
  for (const svg of slides.querySelectorAll("svg[data-chart='b2hist']")) {
    const add = svgAdder(svg);
    const step = 0.5, errors = live.trials.map((t) => t.error_cm).filter((e) => e !== null);
    const counts = Array(Math.ceil(Math.max(...errors) / step)).fill(0);
    for (const e of errors) counts[Math.max(0, Math.ceil(e / step) - 1)] += 1;
    const W = 540, H = 300, base = H - 62, top = 50, slot = W / counts.length, target = live.score.target_cm;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Knocks per error: " + counts.map((n, i) => `up to ${(i + 1) * step} cm: ${n}`).join("; "));
    counts.forEach((n, i) => {
      const h = (base - top) * n / Math.max(...counts);
      add("rect", { x: i * slot + 2, y: base - h, width: slot - 4, height: h, class: (i + 1) * step <= target ? "live-in" : "live-out" });
      if (n) add("text", { x: (i + 0.5) * slot, y: base - h - 7, "text-anchor": "middle" }, String(n));
    });
    add("line", { x1: 0, x2: W, y1: base, y2: base, class: "axis" });
    add("line", { x1: target / step * slot, x2: target / step * slot, y1: 4, y2: base, class: "limit" });
    add("text", { x: target / step * slot + 8, y: 22, class: "lbl-2" }, `${target} cm target`);
    for (let cm = 0; cm / step <= counts.length; cm += 1) {
      add("text", { x: cm / step * slot, y: base + 26, "text-anchor": cm === 0 ? "start" : cm / step === counts.length ? "end" : "middle", class: "lbl-2" }, String(cm));
    }
    add("text", { x: W, y: H - 6, "text-anchor": "end", class: "lbl-2" }, "error of the estimate, cm; bars: knocks");
  }

  // ---- figure steps ------------------------------------------------------------
  for (const stack of slides.querySelectorAll(".steps[data-figure]")) {
    const name = stack.dataset.figure;
    const n = Number(stack.dataset.steps || 0);
    const files = n ? Array.from({ length: n }, (_, i) => `${name}-step${i + 1}.svg`) : [`${name}.svg`];
    files.forEach((file, i) => {
      const img = el("img", { src: FIGURES + file, alt: stack.dataset.alt || name });
      if (i > 0) {
        img.className = "fragment";
        img.dataset.fragmentIndex = String(i - 1);
      }
      img.addEventListener("error", () =>
        fail(`figure ${file} did not load: serve from the repository root and open /slides/final/`));
      stack.appendChild(img);
    });
  }

  // ---- photos and the demo video -----------------------------------------------
  await Promise.all([...slides.querySelectorAll("figure.photo[data-photo]")].map(async (fig) => {
    const file = fig.dataset.photo;
    const url = SHARED + "media/photos/" + file;
    const frame = el("div", { class: "frame" });
    if (await exists(url)) {
      frame.classList.add("has-photo");
      const img = el("img", { src: url, alt: fig.dataset.what });
      // data-rotate="180": a photo taken upside down is shown turned
      if (fig.dataset.rotate === "180") img.classList.add("rot180");
      frame.appendChild(img);
    } else if ("optional" in fig.dataset) {
      // An optional photo that is missing is left out, and its column closes.
      const parent = fig.parentElement;
      fig.remove();
      if (parent.classList.contains("side-photo")) parent.classList.add("no-photo");
      return;
    } else {
      frame.appendChild(el("div", { class: "what" }, "Photo: " + fig.dataset.what));
      frame.appendChild(el("div", { class: "file" }, file));
    }
    fig.prepend(frame);
  }));

  for (const slot of slides.querySelectorAll(".demo-slot[data-video]")) {
    if (await exists(slot.dataset.video)) {
      const video = el("video", { controls: "", preload: "metadata", playsinline: "" });
      slot.appendChild(video);
      // Loaded whole: python's http.server cannot send a part of a file, and
      // without that the browser cannot jump to another time in the film.
      fetch(slot.dataset.video).then((r) => r.blob())
        .then((film) => { video.src = URL.createObjectURL(film); })
        .catch(() => { video.src = slot.dataset.video; });
    }
  }

  // ---- start reveal --------------------------------------------------------------
  const still = params.has("at") || params.has("audit");
  // Screenshots and the audit: fragments appear at once, so a shot taken
  // under load never catches one halfway through its fade.
  if (still) document.documentElement.classList.add("deck-still");

  // ?print-pdf: reveal lays the pages out over several animation frames and
  // then says "pdf-ready". tools/export_pdf.py prints once this flag is set:
  // pages laid out, every image decoded, fonts loaded.
  document.querySelector(".reveal").addEventListener("pdf-ready", async () => {
    await Promise.all([...document.images].map((img) => img.decode().catch(() => {})));
    // KaTeX loads by itself and may be later than the pages: wait until no
    // formula is left as text. If one stays, the export stops with a time-out.
    const raw = () => [...slides.querySelectorAll("section")].some((sec) =>
      [...sec.children].some((c) => !c.matches("aside.notes") && /\\\(|\\\[/.test(c.textContent)));
    while (raw()) await new Promise((r) => setTimeout(r, 50));
    await document.fonts.ready;
    window.deckPdfReady = true;
  });

  await Reveal.initialize({
    width: 1600,
    height: 900,
    margin: 0.04,
    center: false,
    hash: !still,
    slideNumber: "c/t",
    controls: false,
    progress: true,
    transition: still ? "none" : "fade",
    transitionSpeed: "fast",
    pdfSeparateFragments: true,
    pdfMaxPagesPerSlide: 1,
    katex: { local: SHARED + "vendor/katex", delimiters: [
      { left: "\\(", right: "\\)", display: false },
      { left: "\\[", right: "\\]", display: true },
    ] },
    plugins: [RevealMath.KaTeX, RevealNotes],
  });

  const fragmentCount = (slide) =>
    new Set([...slide.querySelectorAll(".fragment")].map((f) => f.dataset.fragmentIndex)).size;

  if (params.has("at")) {
    const [h, f] = params.get("at").split(",").map(Number);
    Reveal.slide(h, 0, f);
  }

  // ---- audit: fragment counts, overflow, smallest text, per slide ----------------
  if (params.has("audit")) {
    await document.fonts.ready;
    const report = { problems, slides: [] };
    const all = Reveal.getSlides();
    for (let h = 0; h < all.length; h++) {
      const slide = all[h];
      const n = fragmentCount(slide);
      Reveal.slide(h, 0, n - 1);
      await new Promise((r) => setTimeout(r, 20));
      const scale = Reveal.getScale();
      const box = document.querySelector(".reveal .slides").getBoundingClientRect();
      let overflow = [];
      let minFont = Infinity;
      for (const node of slide.querySelectorAll("*")) {
        if (node.closest("aside.notes") || node.closest(".katex")) continue;
        const r = node.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) continue;
        const out = r.left < box.left - 1 || r.right > box.right + 1 || r.top < box.top - 1 || r.bottom > box.bottom + 1;
        if (out) overflow.push(`${node.tagName.toLowerCase()}.${node.className}`.slice(0, 60));
        if (node.scrollWidth > node.clientWidth + 2 && getComputedStyle(node).overflow !== "visible") {
          overflow.push(`clipped ${node.tagName.toLowerCase()}.${node.className}`.slice(0, 60));
        }
        if (node.tagName === "TABLE" && node.offsetWidth > node.parentElement.clientWidth + 1) overflow.push("table wider than its column");
        const own = [...node.childNodes].some((c) => c.nodeType === 3 && c.nodeValue.trim());
        if (own && !node.closest("svg")) {
          minFont = Math.min(minFont, parseFloat(getComputedStyle(node).fontSize));
        }
      }
      // Text inside the bus chart scales with its viewBox.
      for (const svg of slide.querySelectorAll("svg[data-chart]")) {
        const k = svg.getBoundingClientRect().width / scale / svg.viewBox.baseVal.width;
        minFont = Math.min(minFont, 22 * k);
      }
      report.slides.push({
        h,
        id: slide.id || "",
        title: (slide.querySelector("h1, h2") || {}).textContent || "",
        fragments: n,
        overflow: [...new Set(overflow)],
        minFontPx: Number.isFinite(minFont) ? Math.round(minFont * 10) / 10 : null,
        katexErrors: slide.querySelectorAll(".katex-error").length,
        formulas: slide.querySelectorAll(".katex").length,
        unrenderedTex: /\\\(|\\\[/.test(slide.innerText),
      });
    }
    report.katexLoaded = typeof window.katex !== "undefined";
    const pre = el("pre", { id: "audit" }, JSON.stringify(report));
    document.body.appendChild(pre);
  }
})();
