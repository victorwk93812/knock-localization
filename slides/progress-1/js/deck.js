// deck.js: fills the slides from data/results.json, then starts reveal.js.
//
// Everything here runs before Reveal.initialize, so the fragment order is
// final when reveal reads it and the KaTeX plugin sees the finished TeX.
//
//   {{key}}                 in any text: replaced by results.display[key]
//   <div class="steps" data-figure="plate-layout" data-steps="4">
//                           stack of figure steps, one fragment per step
//   <table data-table="overview|pins|bom|tests">
//                           table copied from the sources by build_numbers.py
//   <svg data-chart="bus">  the bus budget bars
//   <figure class="photo" data-photo="file.jpg" data-what="...">
//                           the photo if media/photos/file.jpg exists,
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
    const answer = await fetch("data/authors.local.json", { cache: "no-store" });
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

  const chipWord = { pass: "pass", run: "run", part: "partly", todo: "open" };
  const chipClass = { pass: "pass", run: "part", part: "part", todo: "todo" };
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
        fail(`figure ${file} did not load: serve from the repository root and open /slides/progress-1/`));
      stack.appendChild(img);
    });
  }

  // ---- photos and the demo video -----------------------------------------------
  await Promise.all([...slides.querySelectorAll("figure.photo[data-photo]")].map(async (fig) => {
    const file = fig.dataset.photo;
    const url = "media/photos/" + file;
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
      slot.appendChild(el("video", { src: slot.dataset.video, controls: "", preload: "metadata", playsinline: "" }));
    }
  }

  // ---- start reveal --------------------------------------------------------------
  const still = params.has("at") || params.has("audit");

  // ?print-pdf: reveal lays the pages out over several animation frames and
  // then says "pdf-ready". tools/export_pdf.py prints once this flag is set:
  // pages laid out, every image decoded, fonts loaded.
  document.querySelector(".reveal").addEventListener("pdf-ready", async () => {
    await Promise.all([...document.images].map((img) => img.decode().catch(() => {})));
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
    katex: { local: "vendor/katex", delimiters: [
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
