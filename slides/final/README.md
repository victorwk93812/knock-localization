# Final presentation

reveal.js deck, 23 slides and 14 backup slides, planned for 15 to 20 minutes
with the demo. Built on the progress deck (`slides/progress-1/`), from which
it loads the libraries, the fonts, the photos and the authors' names. The
drawings come from `figures/out/`.

## Show it

From the repository root:

```sh
python3 -m http.server 8000
# open http://localhost:8000/slides/final/     (S: speaker notes)
```

If the browser fails: `out/final.pdf`, one page per step.

Names and course are never typed into the deck. `slides/progress-1/README.md`
says how to set them (`tools/authors.py`); this deck reads the same file.

## Slides

| # | Slide | What it says |
|---|---|---|
| 1 | Title | |
| 2 | Goal | The two benchmarks, the targets, where we stand |
| 3 | Plate | Nine accelerometers, four discs |
| 4 | System | Blocks from the plate to the laptop |
| 5 | Sensor bus | One multiplexer, eight equal addresses, the bus budget |
| 6 | Front end | Bias, clamps, filters |
| 7 | Piezo path | ADC, DMA, circular buffer, trigger scan |
| 8 | Accelerometer path | The sensor's own FIFO, the time of one read |
| 9 | Two programs | `knock_live` polls, `knock_collect` waits for the discs |
| 10 | Bench tests | Breadboard against plate |
| 11 | Faults | Six faults and what we changed; the sixth is on slide 37 |
| 12 | Assembly | Photos |
| 13 | Benchmark 1 | The rule and the evaluation of 16 December |
| 14 | Early RMS | No clear advantage on the board, 17 December |
| 15 | Classifier | Target met at the centres, not over the whole cell |
| 16 | t10 | Arrival order and wave speed on the plate |
| 17 | Recording | One knock, step by step |
| 18 | What went wrong | Bus traffic in the piezo samples: the idle recording |
| 19 | What we changed | The silent bus, before and after |
| 20 | Benchmark 2 methods | Methods and splits |
| 21 | Benchmark 2 results | The table, the error map of the best method on unseen points, and the live result beside it |
| 22 | Live demo | Benchmark 2 first, then Benchmark 1; the notes hold the commands, the flash in between and the fallback |
| 23 | Conclusions | |
| 24–37 | Backup | Divider, pin map, parts, test list, bus budget, T7 gains, T7 study, ratio guard, breadboard, ADC loading, latency, collection timing, Benchmark 2 live (arrow map), the fault of sensor I5 |

## Imported results and placeholders

Both results of Benchmark 2 are imported (24 December 2026). The photos are
still missing.

| Where | Command (from the repository root) |
|---|---|
| Slides 2, 17, 20, 21, 23 | `python3 slides/final/tools/import_b2.py evaluate <folder>`, with the output folder of `locate evaluate` ([guide, section 7](../../docs/app/benchmark2-guide.md)) |
| Slides 2, 20 to 23, 36 | `python3 slides/final/tools/import_b2.py live-eval <folder>`, with the output folder of `locate live-eval` |
| Slide 12: missing photos | Put `plate-after.jpg`, `plate-underside.jpg` and `wiring.jpg` into `slides/progress-1/media/photos/`; `knock.jpg` (slide 2) is optional |
| Slide 22: video | Optional: `slides/final/media/demo.mp4` |

After an import:

```sh
python3 slides/final/tools/build_numbers.py
python3 slides/final/tools/check_deck.py --shots   # then look at out/shots/
python3 slides/final/tools/export_pdf.py
```

`test_the_deck_shows_the_imported_numbers` holds the present results: update it
after a new import. `import_b2.py --clear` goes back to the placeholders.

How far the repair of the I5 fault is (slides 11 and 37) is one phrase:
`repair_status` in `data/manual.json`.

The deck draws the error map, the arrow map and the histogram itself, from the imported files;
more points or splits need no change here. If two numbers on it would touch,
the deck shows an error bar and `check_deck.py` fails.

The importer refuses synthetic data and recordings of the simulator, and
results that do not say what they are, and a `live-eval` replay of a session
the model was trained on (its error is near zero and means nothing). `locate` tells from `session.json`
(the source and the person tag). A `live-eval` made with a model file from
before 23 December 2026 is refused as not marked: train the model again with
the same command and score the run with `live-eval --replay`. Do not
change a flag to try the layout: do that in a copy outside the repository.

## Numbers

A `{{key}}` in `index.html` is filled from `data/results.json`, which
`tools/build_numbers.py` writes. It reads logs, firmware sources and
documents; if a sentence it reads changes, it stops with an error. Two other
sources:

- `data/excerpts/`: the lines needed from two recordings of 18 December that
  are not in the repository, cut by `tools/excerpt.py`.
- `data/manual.json`: the few values no committed file states, each with its
  source.

Every slide ends with a line that says what is measured, computed or not run.
Points the repository does not settle are marked `VERIFY:` in the notes.

## Check

```sh
python3 slides/final/tools/build_numbers.py --check
python3 -m pytest slides/final/tests -q
python3 slides/final/tools/check_deck.py
```
