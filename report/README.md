# Final report

LaTeX source of the project's final report. First draft: sections 1 to 7 are
written out, sections 8 to 12 hold the methods, the planned protocol and
placeholders for the results.

## Build

Needs a TeX distribution with `latexmk`, `pdflatex` and `biber` (TeX Live 2025
was used). From this directory:

```sh
latexmk          # builds main.pdf
latexmk -c       # removes the by-products, keeps main.pdf
latexmk -C       # removes main.pdf as well
```

`latexmkrc` sets pdflatex, biber and `main.tex` as the default file. Only
standard packages are used; the class is `article`.

The log contains one line per long table that breaks across pages,
`ignored error: Infinite glue shrinkage found in box being split`. It comes
from the `longtable` package of current LaTeX releases, also for a table with
nothing else in the document, and is not a fault of the report.

`main.pdf` is committed. Build by-products are not (see `.gitignore`).

## Layout

| Path | Content |
|---|---|
| `main.tex` | Preamble, title page, abstract, and the `\input` lines |
| `sections/NN-name.tex` | One file per section |
| `appendices/X-name.tex` | One file per appendix |
| `figures/*.tex` | Figures drawn for the report only (TikZ, pgfplots) |
| `figures/plotdata/*.csv` | Numbers the plots read; written by the scripts, committed |
| `scripts/` | The two scripts that write `figures/plotdata/` |
| `refs.bib` | Bibliography (biblatex, biber) |

## Things to fill in

At the top of `main.tex`: `\reportauthors`, `\reportcourse`,
`\reportinstitution`, `\reportdate`, `\reportrepo`. `\draftstate` is the date
the text describes; change it when the text is brought up to date.

## Open items: `\todo` and `\verify`

- `\todo{...}`: not built or not measured yet.
- `\verify{...}`: stated from memory or from a secondary source; check it
  against the primary source (a datasheet, a manual, a textbook).
- `\begin{placeholder}{title} ... \end{placeholder}`: a block that is still
  to be written.

All three print visibly in colour. `\todo` and `\verify` are numbered (T1,
T2, ... and V1, V2, ...) and collected in the section "Open items" at the end
of the PDF. To list them in the source:

```sh
grep -n '\\todo{\|\\verify{' main.tex sections/*.tex appendices/*.tex refs.bib
```

Do not use them inside a caption. When an item is done, delete the macro and
keep or rewrite its text.

Rule for numbers: a measured value names its log file (in the text, a table
caption or a figure caption) or the status notes; a value that is not measured
is a `\todo`; a datasheet value that could not be checked in
`references/` is a `\verify`.

## Figures

### Shared figures

Figures that the report shares with the slides and the documentation are
included from `../figures/out/<name>.pdf` (the built PDFs in the `figures/`
directory at the top of the repository) through

```latex
\sharedfig[width]{name}{caption}{label}
```

While a file does not exist, a framed box with its path is printed in its
place, so the report builds without them. The names are defined in one place,
near the top of `main.tex`:

| Macro | File expected | Used in |
|---|---|---|
| `\figPlateLayout` | `../figures/out/plate-layout.pdf` | Section 2 |
| `\figBlockDiagram` | `../figures/out/system-blocks.pdf` | Section 2 |
| `\figBreadboard` | `../figures/out/breadboard-layout.pdf` | Section 3 |
| `\figSensorBus` | `../figures/out/sensor-bus.pdf` | Section 4 |
| `\figPiezoChannel` | `../figures/out/piezo-channel.pdf` | Section 4 |
| `\figAdcLoading` | `../figures/out/adc-loading.pdf` | Section 4 |

If a file is renamed, change its definition; nothing else refers to the
names.

### Report-only figures

Drawn in `figures/*.tex` and included with `\ownfig{file}{caption}{label}`:

| File | Content | Data |
|---|---|---|
| `frontend-response.tex` | Frequency response of the piezo input circuit | `frontend.csv` (model) |
| `idle-level.tex` | Idle level against bias resistor, model and two measured points | in the file |
| `readout-timing.tex` | One 20 ms readout round | values from the t04 log, in the file |
| `knock-fsm.tex` | Knock detection as a state machine | none |
| `fault-fsm.tex` | Fault handling per sensor | none |
| `dispersion.tex` | Bending-wave speed and wavelength | formula in the file |
| `quantization-floor.tex` | Cells, cell centres, test grid | none |
| `odr.tex` | Measured output rate per sensor | `odr.csv` (logs) |
| `noise.tex` | Measured noise per sensor | `noise.csv` (logs) |
| `tdoa-dop.tex` | Dilution of precision of the arrival-time method, for the disc positions planned and built | `tdoa_dop.csv` (model) |

## Regenerating the plot data

Both scripts need only Python 3 and its standard library. Run them from the
top of the repository:

```sh
python3 report/scripts/extract_logs.py    # measured values, from docs/bench/results/*.log
python3 report/scripts/model_curves.py    # computed curves; prints every calculated number
```

- `extract_logs.py` parses the saved bench logs and writes `odr.csv`,
  `noise.csv`, `t04_loop.csv` and `piezo_idle.csv`. Logs that are not in the
  working tree are read with `git show` from the branch
  `origin/docs/t09-result` (the logs of 9 December); after that branch is
  merged, the files are found directly.
- `model_curves.py` writes `frontend.csv`, `floor.csv` and `tdoa_dop.csv`,
  and prints the numbers quoted in sections 4, 6, 9 and 10 (filter corners,
  clamp currents, the ADC-loading model, plate constants and wave speeds,
  mode count, quantization floor, bus budget, latency, dilution of
  precision for both sets of disc positions, disc clearances and delays).
  Run it to check a calculation in the text.

The directory is called `plotdata` because the repository ignores directories
named `data`.

## Before submitting

- Fill in the placeholders at the top of `main.tex`.
- Work through the section "Open items" of the PDF.
- Bring `\draftstate` and the "State" paragraphs of sections 1, 9 and 10 up
  to date.
- Check that the six shared figures exist in `../figures/out/`, so that no
  placeholder box is printed.
