# Final presentation

reveal.js deck, 23 slides and 13 backup slides, planned for 15 to 20 minutes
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
| 11 | Faults on the bench | Five faults and what we changed |
| 12 | Assembly | Photos |
| 13 | Benchmark 1 | The rule and the evaluation of 16 December |
| 14 | Early RMS | No clear advantage on the board, 17 December |
| 15 | Classifier | Target met at the centres, not over the whole cell |
| 16 | t10 | Arrival order and wave speed on the plate |
| 17 | Recording | One knock, step by step |
| 18 | What went wrong | Bus traffic in the piezo samples: the idle recording |
| 19 | What we changed | The silent bus, before and after |
| 20 | Benchmark 2 methods | Methods and splits |
| 21 | Benchmark 2 results | **Placeholder** |
| 22 | Live demo | |
| 23 | Conclusions | |
| 24–36 | Backup | Divider, pin map, parts, test list, bus budget, T7 gains, T7 study, ratio guard, breadboard, ADC loading, latency, collection timing, Benchmark 2 live (**placeholder**) |

## Placeholders and what fills them

| Where | Command (from the repository root) |
|---|---|
| Slides 2, 20, 21, 23 | `python3 slides/final/tools/import_b2.py evaluate <folder>`, with the output folder of `locate evaluate` ([guide, section 7](../../docs/app/benchmark2-guide.md)) |
| Slides 22, 36 | `python3 slides/final/tools/import_b2.py live-eval <folder>`, with the output folder of `locate live-eval` |
| Slides 12, 22: missing photos | Put `plate-after.jpg`, `plate-underside.jpg`, `wiring.jpg` and `avatar.jpg` into `slides/progress-1/media/photos/`; `knock.jpg` (slide 2) is optional |
| Slide 22: video | Optional: `slides/final/media/demo.mp4` |

After an import:

```sh
python3 slides/final/tools/build_numbers.py
python3 slides/final/tools/check_deck.py --shots   # then look at out/shots/
python3 slides/final/tools/export_pdf.py
```

and remove `test_no_benchmark_2_results_are_in_the_deck`, which guards the
present state. `import_b2.py --clear` goes back to the placeholders.

The importer refuses synthetic data and recordings of the simulator. Do not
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
