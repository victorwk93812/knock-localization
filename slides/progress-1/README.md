# Progress demo 1: slide deck

A reveal.js deck of 14 slides and 6 backup slides. reveal.js, KaTeX and the
Inter font are in `vendor/`, so nothing is fetched while presenting. The
figures are the shared set in [`/figures`](../../figures/README.md); the
numbers come from the bench logs through `data/results.json`.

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
"Backup" divider (slide 15): pin map 16, bill of materials 17, test list 18,
ratio guard 19, breadboard layout 20.

The speaker notes name the source of every statement. Two marks in them:

- `VERIFY:` something the repository does not settle. Check it before saying it.
- `TODO after first run`: a slot for a result that does not exist yet.

## Before presenting

1. Replace `AUTHOR 1`, `AUTHOR 2` and `COURSE` on the title slide in `index.html`.
2. Add the photos: see [media/photos/README.md](media/photos/README.md).
3. Optional: put a recording at `media/demo.mp4`; see [media/README.md](media/README.md).
4. Run the checks below and look at the PDF.

## After the first run of Benchmark 1

The deck claims no accuracy and no latency. The slots are dashed coral boxes:

| Where | What to put |
|---|---|
| Slide 4, "Today" box | what has run by then |
| Slide 12, "Zone accuracy" | hit rate, number of knocks, where the log is |
| Slide 12, "Latency" and the two "to be measured" rows | measured values from T12 |
| Slide 13, the three lines and the box under them | what the demo shows |

Put new measured values into `tools/build_numbers.py` (read them from the
log, add a test) and write `{{key}}` on the slide; do not type the number
into `index.html`.

## Numbers

```sh
python3 slides/progress-1/tools/build_numbers.py     # logs and docs -> data/results.json, figures/numbers.tex
python3 -m pytest slides/progress-1/tests -q         # extraction, arithmetic, freshness
```

`build_numbers.py` reads the valid logs in `docs/bench/results/`, the notes
in `docs/bench/STATUS.md` (for the piezo values, which have no log), the
design values and tables of `Final_Proposal_v2_EN.md` and the pin map in
`firmware/knock-bench/src/board.rs`. Values from prose are matched with
regular expressions: if a sentence changes, the script stops with the name
of the missing statement, so the deck cannot keep a number its source has
dropped. All arithmetic (bus budget, filter corners, ADC loading, latency
budget, ratio guard) is in the `calc` function and nowhere else.

On a slide, `{{t04.loop_max_ms}}` is replaced by the string under `display`
in `results.json` when the deck loads; it also works inside formulas and
notes. Tables with `data-table` are filled from `tables` and `tests`. Typed
by hand are only counts that are part of the design's wording (nine sensors,
four discs, 3 × 3 cells), component values in the circuit list, and
addresses and pin names.

After a change to a log, a doc or the script: run the script, then
`python3 figures/build.py adc-loading` (the only figure that prints numbers).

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

One page per step, so the PDF can be clicked through like the deck. The
committed PDF is the state of the last export; export again after any change.
Photos that are missing appear as grey boxes in it too.

## Layout of this folder

```text
index.html         the slides
css/deck.css       theme: colours, type, layouts
js/deck.js         numbers, tables, bus chart, figure steps, photos, reveal set-up
data/results.json  generated by tools/build_numbers.py
media/             photos/ and demo.mp4 (added by hand)
tests/             pytest for the numbers
tools/             build_numbers.py, check_deck.py, export_pdf.py, deckserver.py
vendor/            reveal.js 6.0.2, KaTeX 0.19.1, Inter (with their licences)
out/               progress-1.pdf; shots/ is ignored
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
