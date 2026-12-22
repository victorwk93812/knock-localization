# Progress demo 1: slide deck

> **Frozen since 22 December 2026.** This deck records the talk of 17 December.
> `data/results.json` and the slides stay as presented. Its number builder and
> tests read documents that have moved on since, so `build_numbers.py` and
> `tests/` no longer pass on `main`; run them at commit `54e1a99`. The current
> deck is [`slides/final/`](../final/README.md).

A reveal.js deck of 15 slides and 8 backup slides. State: 17 December 2026,
after the assembly, the tests on the plate and the first evaluation of
Benchmark 1 (16 December). reveal.js, KaTeX and the
Inter font are in `vendor/`, so nothing is fetched while presenting. The
figures are the shared set in [`/figures`](../../figures/README.md); the
numbers come from the bench logs and the evaluation file through
`data/results.json`.

All commands below run from the repository root.

## Serve and present

```sh
python3 -m http.server 8000
```

Open <http://localhost:8000/slides/progress-1/>. Serve the **repository
root**, not this folder: the slides load the figures from `/figures/out/`.
Opening `index.html` as a file does not work (the browser blocks the data
file). If a figure or the data file is missing, a red bar at the top of the
slide says which.

| Key | Does |
|---|---|
| `→` / `Space` / `PageDown` | next step or slide (a presenter remote sends these) |
| `←` / `PageUp` | one step back |
| `S` | speaker view in a second window: notes, next slide, clock |
| `F` | full screen |
| `Esc` or `O` | overview of all slides |
| `G`, a number, `Enter` | jump to that slide |
| `B` or `.` | black screen |

The slide number is at the bottom right. Backup slides come after the
"Backup" divider (slide 16): pin map 17, bill of materials 18, test list 19,
ratio guard 20, breadboard layout 21, ADC loading 22, latency budget 23.

The speaker notes name the source of every statement. Two marks in them:

- `VERIFY:` something the repository does not settle. Check it before saying it.

Every slide says which of its numbers are measured, which are analysis of
recordings and which have not run yet; keep that when editing.

## Before presenting

1. Put the names on the title slide: see [Authors' names](#authors-names).
   Do not type them into `index.html`.
2. Take the four missing photos of the finished plate (`plate-after.jpg`,
   `plate-underside.jpg`, `wiring.jpg`, `avatar.jpg`; optionally `knock.jpg`):
   see [media/photos/README.md](media/photos/README.md). Until then slides 10
   and 14 show grey frames with the file names. The photos there now show the
   state before assembly, and the captions say so.
3. Optional: put a recording at `media/demo.mp4`; see [media/README.md](media/README.md).
4. Run the checks below and look at the PDF.

## Authors' names

The repository is public, so the title slide in `index.html` carries the
placeholders `AUTHOR 1 · AUTHOR 2` and `COURSE`, and the committed PDF shows
them. The names come from a file that git ignores:

```sh
cp authors.env.example authors.env                # once; then fill in authors.env
python3 tools/authors.py                          # -> data/authors.local.json (ignored)
python3 slides/progress-1/tools/export_pdf.py     # -> out/progress-1.named.pdf (ignored)
```

While `data/authors.local.json` exists, the deck in the browser shows the
names and the course (reload the page), and the export goes to
`out/progress-1.named.pdf`; `out/progress-1.pdf` is not touched. No tracked
file changes. Back to the public build:

```sh
python3 tools/authors.py --clear                  # removes the local files, keeps authors.env
python3 tools/authors.py --status                 # says which build is active, prints no names
```

`authors.env` holds `AUTHOR_1`, `AUTHOR_2` (more with `AUTHOR_3`, ...) and
`COURSE`. A name in any script works on the slides, Chinese characters
included; a character the deck's font (Inter) does not have is drawn in a
font of the system. The report needs a romanized form of such a name
(`AUTHOR_1_ROMAN`, see [report/README.md](../../report/README.md)); the
slides ignore it. "Claude (Anthropic)" after the names is part of
`index.html`.

`tools/authors.py` has its own tests: `python3 -m pytest tools -q`.

## What is still open on the slides

Benchmark 1 has run; its result is on slides 2, 12 and 14. Still empty:

| Where | Waits for |
|---|---|
| Slide 10, three grey frames; slide 14, one | the photos named above |
| Slide 23 (backup), dashed box and the "to be measured" row | T12: the end-to-end latency |
| Slide 13 | the early RMS on the board: replace the analysis by a measured evaluation |
| Slide 12, last sentence of the box | a full evaluation with the settings of the demo |

Put new measured values into `tools/build_numbers.py` (read them from the
log or the result file, add a test) and write `{{key}}` on the slide; do not
type the number into `index.html`. A new evaluation goes to
`docs/app/results/` with its `log` and `labels` fields reduced to file names
(the script refuses a path there); point `EVAL` in the script at it.

## Numbers

```sh
python3 slides/progress-1/tools/build_numbers.py     # logs and docs -> data/results.json, figures/numbers.tex
python3 -m pytest slides/progress-1/tests -q         # extraction, arithmetic, freshness
```

`build_numbers.py` reads:

| Source | For |
|---|---|
| `docs/bench/results/*.log` (the valid ones) | bus scan, soak, throughput, rates, noise, piezo idle levels, the recovery run of 9 December; the four `_glued` logs of 16 December for the assembled plate |
| `docs/app/results/2026-12-16_152935_eval.json` | Benchmark 1 on the plate: every knock of the evaluation, counted again by the script |
| `data/manual.json` | typed by hand, each entry with its source: the T7 solver output, the first live sessions, the settings on the board, the study of the T7 windows. Their recordings are in `data/`, which git ignores |
| `docs/bench/STATUS.md` | the piezo values of the first front end, which have no log; the range of the ADC's capacitance; the false knocks from the one-sample spikes |
| `docs/bench/tests/t09_piezo_dc.md` | the ADC loading: first estimate, full model, the fit to each network |
| `Final_Proposal_v2_EN.md` | design values, targets, tables, the test grid |
| `docs/app/benchmark1.md` | settings of the default build (the demo configuration), the early RMS behind its switch and that it has not run on the board, the latency budget |
| `host/live/README.md` | the laptop program's reaction time |
| `firmware/knock-bench/src/board.rs` | pin map |
| `figures/plate-layout.tex` | piezo positions and foot size (defined there once) |

Values from prose are matched with regular expressions: if a sentence
changes, the script stops with the name of the missing statement, so the
deck cannot keep a number its source has dropped. All arithmetic (bus
budget, filter corners, ADC loading, latency sums, ratio guard, the geometry
factor of the arrival-time method) is in the `calc` function, and that on
the plate's measurements (accuracy and its interval, the guard decided again
with other ratios, shares of the study) in `calc_plate`, and nowhere else.

On a slide, `{{t04.loop_max_ms}}` is replaced by the string under `display`
in `results.json` when the deck loads; it also works inside formulas and
notes. Tables with `data-table` are filled from `tables` and `tests`; the
charts with `data-chart` (bus budget, the evaluation's matrix of knocked
against reported zone, the study's bars) are drawn from `calc`, `eval` and
`manual`. Typed
by hand are only counts that are part of the design's wording (nine sensors,
four discs, 3 × 3 cells), component values in the circuit list, and
addresses and pin names.

After a change to a log, a doc or the script: run the script, then
`python3 figures/build.py adc-loading` (the only figure that prints numbers).
To move the piezo discs: change `\pzx` and `\pzy` in
`figures/plate-layout.tex`, run the script, build `plate-layout`.

## Figures

```sh
python3 figures/build.py            # all figures, every step, PDF and SVG
```

See [figures/README.md](../../figures/README.md). A stepped figure on a slide
is `<div class="steps" data-figure="NAME" data-steps="N">`; each click shows
the next `figures/out/NAME-stepK.svg`.

## Check the deck

```sh
python3 slides/progress-1/tools/check_deck.py            # audit at 1920 × 1080 and 1280 × 720
python3 slides/progress-1/tools/check_deck.py --shots    # and a PNG of every step
```

Needs Chromium (`chromium` on the PATH, or set `CHROMIUM`). The audit fails
on content that leaves a slide, text under 20 px, a formula that did not
render, a `{{key}}` without a value, and anything that needs the network.
The PNGs go to `out/shots/` (not committed). Look at them after a layout
change: the audit does not see overlaps.

Two URL switches help when working on one slide. `?at=6,1` opens slide 7
with its first two steps shown, without transitions: both numbers count from
0, and `-1` as the second means no step yet. `?audit` prints the audit as
JSON.

## PDF backup

```sh
python3 slides/progress-1/tools/export_pdf.py     # -> slides/progress-1/out/progress-1.pdf
```

One page per step (65 pages), so the PDF can be clicked through like the
deck. The committed PDF is the state of the last export; export again after
any change. Photos that are missing appear as grey boxes in it too.

The committed PDF is the public build, with the placeholders on the title
slide. While `data/authors.local.json` exists the script writes
`out/progress-1.named.pdf` instead (see [Authors' names](#authors-names)) and
refuses `--out` pointing at the committed file. Before exporting the PDF that
is committed, run `python3 tools/authors.py --clear`.

The script opens the deck with `?print-pdf` in headless Chromium and prints
when the deck reports that its pages are laid out and its images decoded
(`window.deckPdfReady`, set in `js/deck.js`). It refuses to write a PDF with
fewer than 20 pages.

## Layout of this folder

```text
index.html         the slides
css/deck.css       theme: colours, type, layouts
js/deck.js         numbers, tables, bus chart, figure steps, photos, reveal set-up
data/results.json  generated by tools/build_numbers.py
data/manual.json   values typed by hand, with their sources (read by build_numbers.py)
data/authors.local.json  names for the title slide; written by /tools/authors.py, ignored by git
media/             photos/ (eight so far, four more to take) and demo.mp4 (added by hand)
tests/             pytest for the numbers
tools/             build_numbers.py, check_deck.py, export_pdf.py, deckserver.py
vendor/            reveal.js 6.0.2, KaTeX 0.19.1, Inter (with their licences)
out/               progress-1.pdf; progress-1.named.pdf and shots/ are ignored
```

Colours mean the same on every slide and in every figure: purple is the
accelerometer path, teal the piezo path, coral the point of the slide or an
open item, grey everything else.

## Updating the vendored libraries

Only the files the deck loads are kept. From a scratch folder outside the
repository:

```sh
npm install reveal.js@6.0.2 katex@0.19.1 @fontsource-variable/inter@5.3.1
```

Copy `reveal.js/dist/{reveal.js,reveal.css,reset.css}` and
`dist/plugin/{math.js,notes.js}`, `katex/dist/{katex.min.js,katex.min.css}`,
`dist/contrib/auto-render.min.js` and `dist/fonts/*.woff2`, and the two
Inter `woff2` files named in `css/deck.css`, each with its `LICENSE`. Do not
commit `node_modules`.
