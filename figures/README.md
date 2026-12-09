# Figures

One source for the slides and the report. Each figure is a standalone TikZ
file; `build.py` turns it into a PDF (for LaTeX) and an SVG (for the slides).
The built files in `out/` are committed, so the slides work on a machine
without TeX.

| Figure | Steps | Shows | Source of the content |
|---|---|---|---|
| `plate-layout` | 4 | Plate, 3 × 3 cells, I0–I8, P0–P3, feet, cables, electronics | proposal §2, `docs/bench/assembly.md` |
| `system-blocks` | 5 | Sensors → breadboard → STM32 tasks → serial link → laptop | proposal §4, `docs/bench/README.md` §1 |
| `sensor-bus` | 4 | I2C1 trunk, multiplexer, eight channels, the module at 0x69, straps | proposal §3.2–3.3, `docs/bench/tests/t02_mux_scan.md`, pin map in `firmware/knock-bench/src/board.rs` |
| `piezo-channel` | 5 | VMID bias and one piezo channel up to the ADC pin | proposal §3.3, `docs/bench/tests/t09_piezo_dc.md` |
| `adc-loading` | 2 | Bias resistor against the running ADC, before and after | `docs/bench/STATUS.md`, notes on t09 |
| `breadboard-layout` | none | One piezo channel on the breadboard, hole by hole | `docs/bench/tests/t09_piezo_dc.md` |

In `plate-layout` the piezo discs are to scale (27 mm); the module symbols are
not (the documents give no module size).

## Build

```sh
python3 figures/build.py                # every figure
python3 figures/build.py sensor-bus     # only the named ones
python3 figures/build.py --clean        # empty build/ and out/ first
```

Needs `lualatex` (TeX Live with `circuitikz` and the `inter` font package)
and `pdftocairo` (poppler). It runs at most four compilers at once. The first
run after installing TeX takes longer: LuaTeX indexes the fonts once.

Output in `out/`:

- `<name>.pdf`, `<name>.svg`: the complete figure. Use this one in the report:
  `\includegraphics{../figures/out/plate-layout.pdf}`.
- `<name>-step<k>.pdf`, `<name>-step<k>.svg`: the figure up to step *k*, for
  the slides.

`build/` holds TeX's by-products and is ignored by git.

## Steps

A figure that builds up declares its number of steps in a comment near the
top, and wraps what belongs to a later step in `\fromstep`:

```latex
%! steps = 4
...
\fromstep{2}{ \node ... ; }   % drawn in step 2 and later
```

`build.py` compiles such a figure once per step, with `\figstep` set on the
command line (`\def\figstep{2}\input{plate-layout.tex}`), and once without,
which draws everything. Every step has the same canvas (`\kncanvas`), so the
slides can stack the SVGs and they line up exactly. The last step and the
complete figure are the same drawing.

By hand, for one step:

```sh
cd figures
lualatex -output-directory=build -jobname=plate-layout-step2 '\def\figstep{2}\input{plate-layout.tex}'
```

## Style

`knockfig.sty` holds everything the figures share. Keep to it, so the figures
look like one family:

- **Type:** Inter, never smaller than 9 pt (`\knbase`). Write units as text
  (`10 kΩ`, `10 µF`); the font has the glyphs.
- **Canvas:** at most 14 cm × 9.6 cm. On a slide that is about 70 px per cm,
  so 9 pt text stays above 20 px.
- **Colour, one meaning each:** purple (`knAccel`) is the accelerometer path,
  teal (`knPiezo`) the piezo path, coral (`knAccent`) what the figure is
  about (a node name, the loading resistor), grey (`knMuted`) background
  structure. Styles: `kn accel`, `kn piezo`, `kn box`, `kn note`, `kn arrow`.
- **Lines:** `\knthin` 0.5 pt, `\knline` 0.8 pt, `\knstrong` 1.2 pt. No
  shadows, no gradients.

## Numbers

`numbers.tex` is written by `slides/progress-1/tools/build_numbers.py` from
the bench logs and `docs/bench/STATUS.md`. `adc-loading.tex` reads its values
from there (`\numRadc`, `\numAfterModel`, ...). Do not edit it by hand; run
the script, then build the figures again.

## Adding a figure

1. Copy the frame below to `<name>.tex`.
2. Draw inside the canvas. Add `%! steps = N` and `\fromstep` if it builds up.
3. `python3 figures/build.py <name>`, look at `out/<name>.pdf`, and add a row
   to the table above.

```latex
% What the figure shows and which document it follows.
\documentclass{standalone}
\usepackage{knockfig}
\begin{document}
\begin{tikzpicture}
  \kncanvas{(0,0)}{(14,8)}
  ...
\end{tikzpicture}
\end{document}
```
