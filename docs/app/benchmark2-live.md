# Benchmark 2 live: train a method, see the knock position, measure the error

The live part of Benchmark 2 (roadmap M5, "best one live") runs **on the
laptop**. The board keeps running the `knock_collect` firmware unchanged
([`collect.md`](collect.md)); the laptop puts the lines of each knock
together, computes the features with the code of the offline pipeline
([`benchmark2.md`](benchmark2.md)) and asks a method that was fitted
beforehand where the knock was.

Three commands of `host/locate`, plus a helper:

| Command | What it does |
|---|---|
| `train` | Fits one method on recorded sessions and stores it in a model file, with its cross-validated error |
| `live` | A window with the plate and the estimated position of every knock |
| `live-eval` | A guided run at known points (or the replay of one): the error in cm, a summary and two figures |
| `to-log` | Writes a session out as the lines the firmware would send, so that it can be replayed |

> **Status: nothing on this page has run on the board, and no recorded
> session has been through it.** Everything was written and tested against
> synthetic sessions (`locate synth`) and the simulator of the recorder
> (`host/collect/kc_sim.py`). Every number and every figure below is from
> such data and is labelled so. They show that the programs do what they
> say; they say nothing about the error on the real plate. See
> [What is unverified](#what-is-unverified).

## The short way

From `host/`, after `uv sync` once. The board runs `knock_collect`; flashing
it is described in [`collect.md`](collect.md).

```sh
# 1. record sessions with the recorder (host/collect/README.md), then:
uv run python -m locate train ../data/collect/<stamp>_main... --method 2d-knn-imu --out ../data/locate/model.npz

# 2. the window
uv run python -m locate live --port /dev/ttyACM0 --model ../data/locate/model.npz

# 3. the number: 2 knocks on each of the 35 grid points
uv run python -m locate live-eval --port /dev/ttyACM0 --model ../data/locate/model.npz --person A
```

Without a board, on made-up data:

```sh
uv run python -m locate synth --out ../data/collect-synthetic                      # SYNTHETIC sessions
uv run python -m locate train ../data/collect-synthetic --method 2d-gp-imu --out ../data/locate/synthetic-model.npz
uv run python -m locate live --sim --model ../data/locate/synthetic-model.npz      # click on the plate
uv run python -m locate live-eval --sim --model ../data/locate/synthetic-model.npz # Space knocks at the point asked for

# a synthetic session as a stream, replayed and scored
uv run python -m locate to-log ../data/collect-synthetic/synthetic-6_newperson --out ../data/locate/synthetic-stream
uv run python -m locate live --replay ../data/locate/synthetic-stream/raw.log --model ../data/locate/synthetic-model.npz
uv run python -m locate live-eval --replay ../data/locate/synthetic-stream/raw.log --model ../data/locate/synthetic-model.npz
```

## Which method

`train` takes any method that `evaluate` offers, except `floor` (it reads the
true position of the knock, so it cannot answer a new one).

| `--method` | Reads | Remark |
|---|---|---|
| `b1` | accelerometers | Benchmark 1: the centre of the cell of the largest sensor. A reference. |
| `2a` | accelerometers | Centroid, exponent fitted. |
| `2b`, `2b+gains` | accelerometers | Decay model, two parameters (and nine gains) fitted. |
| `2c` | piezo arrival times | One wave speed fitted. Needs at least 3 arrival times per knock. |
| `2d-knn`, `2d-gp`, `2d-mlp` | accelerometers, arrival times, piezo peaks | Regression on all three blocks. A knock needs every one of them. |
| `2d-knn-imu`, `2d-gp-imu`, `2d-mlp-imu` | accelerometers | **The fallback.** The same regressions on the nine normalised accelerometer amplitudes alone. |

The methods of the last row are new. They exist because of what is known
about the real plate:

- Knocks above the discs drive the piezo inputs to the ADC limits (t09 on the
  plate). The onset of a clipped channel may still be usable; its peak is
  not. If the piezo inputs turn out unusable, a method that does not read
  them still works.
- The accelerometer amplitudes behave like a fingerprint of the plate's low
  modes, not like a decay with distance: a centroid needed an exponent of
  about 8 to stop being pulled to the middle, and a linear classifier on the
  nine normalised amplitudes clearly beat the largest-sensor rule
  ([`benchmark1.md`](benchmark1.md), last section). That speaks for learning
  the map from amplitudes to position (`2d-*-imu`) and against `2a` and
  `2b`, which assume a decay. It is a reason to try them first, not a
  result: no `2d-*-imu` model has seen a real knock.

The accelerometer-only methods can be compared with the others offline:

```sh
uv run python -m locate evaluate <sessions> --out <dir> --imu-only                  # floor, b1, 2a, 2b, 2b+gains, 2d-*-imu
uv run python -m locate evaluate <sessions> --out <dir> --methods 2d-knn,2d-knn-imu # side by side
```

## `train`

```sh
uv run python -m locate train <sessions>... --method <name> --out <model>
```

`<sessions>` are session directories, or one directory that holds them, as
for `evaluate`. The command

1. computes the features of all knocks;
2. cross-validates the method with the splits of the offline evaluation
   (random, leave-points-out, leave-person-out, and one robustness split per
   other set) and prints the error of each;
3. fits the method once, on the knocks of the main set, and writes the model.

| Option | Meaning | Default |
|---|---|---|
| `--method` | One of the names above | required |
| `--out` | Model file; `.npz` is added if missing. A readable `.json` is written beside it | required |
| `--fit-on main\|all` | Fit on the main set (what the cross-validation trains on), or on every knock given | `main` |
| `--main-set` | `set` of the sessions that are cross-validated and fitted on. If no session has it, all knocks are used | `main` |
| `--folds`, `--seed` | Folds of the cross-validation; seed of the folds and of the models | 5, 0 |
| `--gains`, `--band`, `--times`, `--onset-k-sigma`, `--onset-min-counts`, `--onset-guard`, `--include-rejected` | The feature options of `evaluate` ([`benchmark2.md`](benchmark2.md)). They are stored in the model and used again live | as `evaluate` |

### The model file

One `.npz` of plain arrays; no pickled object, no `joblib` file.

| Key | Content |
|---|---|
| `meta` | A JSON text (the same as the `.json` beside the model): method name, what the fit chose (`params`), the inputs it reads, the feature options (gains, band, time source, onset settings), the dataset format, the window sizes and rates of the sessions, the sessions (base name, set, person tag, tool, force, knock counts, whether fitted on), the knock counts, the cross-validated error of every split, seed and folds, library versions |
| `feat/<name>` | The features of the knocks the method was fitted on |
| `xy_cm`, `point` | Their labels and knock points |
| `check_xy` | What the fitted method answered for those knocks |

**The fitted state is not in the file.** When a model is loaded, the method
is fitted again on the stored features with the stored seed, and its answers
for those knocks are compared with `check_xy`. If any differs by more than
0.05 cm, loading stops with a message that says so (a different library
version or machine can do that; train again there). This is the same for
every method, needs no file that executes code when opened, and does not
break when scikit-learn changes its internals. It costs the fitting time at
every start, which the program prints. Measured on the laptop with 525
synthetic knocks: under 0.2 s for `b1`, `2a` and the k-NN, 0.5 to 1.2 s for
the others (the time includes answering all 525 knocks for the check).

The file holds base names only: no directory of the machine it was made on.
It does hold the features of the training knocks.

## `live`

```sh
uv run python -m locate live --port /dev/ttyACM0 --model <model>
```

![The live window, from simulated knocks](img/b2-live-window.png)

*Rendered without a display from **simulated** knocks (`--sim`) and a model
trained on **synthetic** sessions. The positions and times in it are not
measurements.*

What the window shows:

- **The plate from above**, the breadboard edge (y = −10 cm) at the bottom:
  the 3 × 3 cells, the nine accelerometers (squares, `I0`…`I8`), the four
  discs (circles, `P0`…`P3`).
- **The estimate of the last knock**: a filled circle with cross-hairs and
  its coordinates; a ring around it for the first 0.8 s. An estimate that
  falls outside the plate is drawn hollow at the edge; the numbers beside the
  plate are the real ones.
- **A trail** of the estimates before it (`--trail`, default 8), the older
  the fainter, numbered −1, −2, … back in time.
- The accelerometer with the largest amplitude of the last knock is filled,
  with its peak in mg; a disc whose input clipped is red.
- **Beside the plate**: x and y in cm; the zone the estimate falls in; the
  time from the knock's first line to the frame that shows the estimate,
  and its two parts (first line to last line; last line to the estimate
  ready); the knock number, its trigger source and the firmware's flags;
  notes (clipped discs, saturated or missing accelerometers); the model and
  how many knocks had an estimate.
- **The frame** around the plate is blue after an estimate and amber after a
  knock without one.
- With `--sim`, a cross marks where the knock was made, and the error is
  shown.

A knock is shown as **NO ESTIMATE**, with the reason in words and no point,
when

- the serial link damaged it (a line lost or garbled, no `E:` line);
- no settings line has come yet, or the firmware's window sizes or rates
  differ from those of the sessions the model was trained on (the peak over
  another window is another number);
- the firmware sent no piezo rows (flag `no_piezo`) and the method reads the
  piezos;
- the method has none: fewer than 3 arrival times for `2c`; for a
  regression, a sensor without data, a disc without onset or (if trained
  that way) a clipped disc among those it was trained with; fewer than 4
  usable accelerometers for `2b`.

A knock without piezo rows is still answered by a method that reads only the
accelerometers, with a note. The other flags (`piezo_clip`, `imu_clip`,
`imu_missing`, `imu_short`, `adc_lost`, `fifo_overflow`) are shown and do not
by themselves withhold an estimate: whether a clipped or missing value
matters is decided by the method, as in the offline evaluation.

Every received line is written with its host time to
`data/locate/live/<date_time>.log`, in the format of `raw.log`. Such a log
can be replayed.

| Option | Meaning | Default |
|---|---|---|
| `--model` | Model file of `train` | required |
| `--port`, `--baud` | Serial port of the board | –, 921 600 |
| `--replay FILE` | Take the lines from a log (of the recorder, of `live`, of `to-log`) with their recorded spacing | – |
| `--speed`, `--max-gap S` | Replay faster; shorten pauses in the log to S seconds. The times shown shrink with `--speed` | 1, – |
| `--sim` | The simulator of the recorder. A click knocks where it points, Space at a random place, D sends a damaged knock | off |
| `--sim-auto S`, `--sim-seed`, `--sim-damage P` | A simulated knock S seconds after the simulated firmware is armed; seed; share of knocks damaged on the link | –, 1, 0 |
| `--no-window` | One line per knock on the terminal. With `--sim`, type `k`, `k X Y`, `d` or `q` and press Enter | window |
| `--trail N` | Earlier estimates kept on the plate | 8 |
| `--out DIR` | Where the log goes | `data/locate/live` |
| `--size WxH`, `--fullscreen`, `--dark` | The window | 1280x720 |
| `--exit-at-end`, `--duration S`, `--screenshot PNG` | For scripted runs: stop when the replay has finished, or after S seconds; save the last frame | – |

Keys: Q or Esc quit, F full screen, T light/dark, C clear the trail.

At the end the program prints how many knocks had an estimate, the reasons
of those that had none, and the times.

### The time from knock to estimate

Three times are kept per knock, all on the laptop's clock:

1. the arrival of its first line (`K:`),
2. the arrival of its last line (`E:`),
3. the estimate ready, and then the frame (or terminal line) that shows it.

By the firmware's design, 1 → 2 is about 0.4 s: 180 `I` rows and 1100 `P`
rows at 921 600 baud ([`collect.md`](collect.md)); in the check sessions of
21 December 2026 it was 0.39 to 0.40 s. Before 1 there is another 0.3 s on
the board: since pull request #49 the firmware reads the accelerometers only
after the piezo window, and sends the `K:` line after that readout (about
50 ms of waiting and 270 ms of reading). Both parts are the price of raw
windows. They have not been measured with this program. What was measured, on synthetic knocks, is 2 → 3:

| Run (synthetic) | 2 → estimate ready | 1 → shown |
|---|---|---|
| `live --replay --no-window`, 105 knocks, `2d-gp-imu` | median 7.5 ms, largest 15.0 ms | median 407.5 ms, of which 400 ms is the made-up spacing of `to-log` |
| `live-eval --replay` (from a file, nothing waiting), same knocks | median 3.0 ms, largest 5.0 ms | – |
| `live --sim`, window | about 20 ms | about 23 ms; the simulator hands a knock over in one piece, so 1 → 2 is 0 and the 1281 lines are parsed inside 2 → 3 |

The time from the tap itself to the first line (the firmware waits 50 ms
for the accelerometers before it sends) is not seen by the laptop and is not
in these numbers.

## `live-eval`

```sh
uv run python -m locate live-eval --port /dev/ttyACM0 --model <model> --person A
```

![The guided run, from simulated knocks](img/b2-live-eval-window.png)

*Rendered without a display from **simulated** knocks; model trained on
**synthetic** sessions.*

A guided run. The program asks for one point after the other, takes the next
knock as the answer, and shows the estimate of that knock: an orange dot
with a line to the point that was asked for, and its error in the text at
the lower right.

It is a session of the recorder with an estimate added, on purpose:

- The order, the rule for when a knock counts (the firmware has said
  `# ready`, the point has been shown for `--settle` seconds), undo, skip,
  pause and the window are those of the recorder
  ([`host/collect/README.md`](../../host/collect/README.md)). Amber = wait,
  green = knock now.
- The directory it writes, `data/locate/live-eval/<date-time>_live-eval/`,
  is a session of dataset format 1 (`raw.log`, `labels.jsonl`,
  `session.json`, `knocks.npz`). The same knocks can go through
  `locate evaluate` later, with any method.

By default every point of the recorder's 7 × 5 grid is asked for twice, one
knock per visit, each pass in a new shuffled order (70 knocks).

Keys in the window: R, U or Backspace take the last answer back (the point
is asked for again), S skip the point this time (Shift+S: altogether), P
pause, Q quit and score what there is, F full screen, T colours. With
`--no-window` the same as typed commands: `r` or `u`, `s`, `S`, `p`, `q`.

A knock that the link damaged is not scored and is asked for again. A knock
that arrived whole but for which the method has no estimate **is** scored,
as a miss.

| Option | Meaning | Default |
|---|---|---|
| `--model` | Model file of `train` | required |
| `--port`, `--baud` / `--sim` | The board, or the simulator (Space or `k` knocks near the point asked for) | – |
| `--replay FILE`, `--labels FILE` | Score a logged run again, see below | labels: `labels.jsonl` beside the log |
| `--points FILE` | CSV `id,x_cm,y_cm` of the points, as for the recorder | the 7 × 5 grid |
| `--per-point N` | Knocks per point | 2 |
| `--seed` | Seed of the shuffle (saved in `session.json` and the result) | from the clock |
| `--settle S` | Ignore knocks for S seconds after the point changes or a key is pressed | 1 |
| `--person TAG`, `--tool`, `--force`, `--note` | Stored in `session.json`. A tag such as A or B, never a name | `unknown`, `fingertip`, `medium`, – |
| `--out DIR` | Guided: where the session directory is made. Replay: where the result goes | `data/locate/live-eval`; beside the log |
| `--no-window`, `--size`, `--fullscreen`, `--dark`, `--no-sound` | Display | window, with a tone |
| `--no-plots` | No PNGs | plots on |
| `--sim-auto S`, `--sim-seed`, `--sim-damage P`, `--duration S`, `--screenshot PNG` | For rehearsals and scripted runs | – |

**Which points.** A model that has seen knocks at the 35 grid points is
tested at those same points by default. For the k-NN in particular that is
the easy case (the "random" split of the offline tables, not
"leave-points-out"). To test between the training points, give other points
with `--points`, for example the 24 centres between the grid points:

```sh
python3 -c "print('id,x_cm,y_cm'); [print(f'm{i},{x},{y}') for i, (x, y) in enumerate((x, y) for y in (-6, -2, 2, 6) for x in (-10, -6, -2, 2, 6, 10))]" > between.csv
uv run python -m locate live-eval --port /dev/ttyACM0 --model <model> --points between.csv --person A
```

### Replay

```sh
uv run python -m locate live-eval --replay <run>/raw.log --model <model>
```

computes the estimates again from the logged lines, takes the true points
from the labels of that log, and writes the result as `live_eval_replay.*`.
With the model of the guided run it gives the same trials and the same
score (a test checks this); only the times differ. With another model it
scores that model on the same knocks, without knocking again. It also takes
a session of the recorder (its `raw.log` and `labels.jsonl`) and the output
of `to-log`.

### Result files

In the session's directory (`live_eval.*`), or from a replay
(`live_eval_replay.*`). They name the model, the log and the session by base
name only.

| File | Content |
|---|---|
| `live_eval.json` | `score`, `trials` (per knock: point, true and estimated position, error, zone, flags, reason if no estimate, notes), `per_point`, `counts`, `no_estimate_reasons`, `timing`, the model's description, seed |
| `live_eval.md` | The summary below |
| `live_eval_map.png` | An arrow from every point knocked to its estimate |
| `live_eval_hist.png` | Histogram of the errors |

The numbers of the summary:

| Number | Over |
|---|---|
| mean, median, 90th percentile, largest error, cm | the knocks that have an estimate |
| share with an estimate | all scored knocks |
| share within 2 cm (the target of the proposal) | all scored knocks: a knock without an estimate is a miss |
| share within 3.2 cm | all scored knocks. 3.2 cm is the mean error of a perfect zone classifier for knocks spread evenly over the plate: the floor of Benchmark 1 |
| zone of the estimate = zone of the point | all scored knocks |

Example of `live_eval.md`, **from synthetic data** (the model `2d-gp-imu`
fitted on the two synthetic main sessions, scored on the synthetic session
`synthetic-6_newperson` written out with `to-log`):

```text
| knocks scored | 105 |
| with an estimate | 105 (100.0 %) |
| mean error | 0.89 cm |
| median error | 0.80 cm |
| 90th percentile | 1.69 cm |
| largest error | 2.48 cm |
| within 2 cm | 99.0 % of the scored knocks |
| within 3.2 cm (floor of Benchmark 1) | 100.0 % of the scored knocks |
| zone of the estimate is the zone of the point | 97.1 % of the scored knocks |
```

The offline evaluation gives the same mean for the same model and knocks
(`robust:newperson`: 0.89 cm), as it should: the live path and the offline
path share the feature code and the method. These numbers are small because
the synthetic plate is built from the models the methods assume.

![Error map, synthetic data](img/b2-live-eval-map.png)

*`live_eval_map.png`, **synthetic data**. Each arrow goes from the point
that was knocked (black dot) to the estimate of one knock; darker = longer.
A knock without an estimate would be an orange cross on its point.*

![Error histogram, synthetic data](img/b2-live-eval-hist.png)

*`live_eval_hist.png`, **synthetic data**. Dashed: the 2 cm target; dotted:
the floor of Benchmark 1; orange: the median.*

## `to-log`

```sh
uv run python -m locate to-log <session> --out <dir> [--limit N]
```

writes `<dir>/raw.log` and `<dir>/labels.jsonl` from one session directory:
the knocks as `K:`, `I:`, `P:`, `E:` lines, and the label of each accepted
knock. Its use is to run `live` and `live-eval` on synthetic sessions, which
have no log. The sample values are the session's (the accelerometer values
rounded to whole mg, as the firmware sends them). **The times are made up:**
the lines of a knock are spread over 0.4 s. A log from a synthetic session
says so in its first line and in its labels, and results from it are marked
synthetic. A result counts as real only if the knocks and every session the
model was trained on were recorded from the board; a model file from before
23 December 2026 does not tell, so train it again.

## How it is built

| File (`host/locate/`) | Content |
|---|---|
| `trained.py` | `train`, `save`, `load`: the model file |
| `live_estimate.py` | One knock → position or reason; the times |
| `live_app.py` | State of the display, terminal mode, the window's loop, the `live` command |
| `live_view.py` | Drawing of the live window |
| `live_eval.py` | The guided run, the replay, the score, the summary and the figures |
| `knock_stream.py` | `to-log` |

Nothing is computed twice in two ways:

- Lines → knocks: `collect/kc_protocol.py` (`parse_line`, `KnockAssembler`),
  as in the recorder.
- Knocks → features: `features.extract_windows`, which the offline
  `features.extract` now calls as well. The feature options come from the
  model file.
- Features → position: the method classes of `methods.py`, fitted by their
  own `fit`.
- The guided run is `collect/kc_session.Collector` with one method
  overridden; its window is `collect/kc_view` with the estimate drawn over
  it.

Small changes were made elsewhere so that this is possible, with no change
of behaviour: `RawKnock.imu_arrays()` and `RawKnock.t_end` in
`kc_protocol.py`; a `program` name for the header of `RawLog`; `r` as a
second letter for undo in the recorder's terminal mode; an `overlay` hook in
the recorder's window; `kc_view.draw_plate_base` (the plate without a
session on it).

Tests: `host/tests/test_locate_live.py` (18 tests, headless, about 17 s).

## What is unverified

1. **Nothing has run on the board.** `--port` uses the serial reader that
   `knock_live.py` and the recorder use, but `locate live` and
   `locate live-eval` themselves have only read simulated and replayed lines.
2. **No recorded session has been through `train`.** Whether any method
   reaches a useful error on the real plate is open. The synthetic numbers
   here do not answer that.
3. **The window has only been drawn without a display** (SDL's dummy
   driver), as in the tests of the recorder. Sizes and colours on a real
   screen, and full screen, were not looked at.
4. **The 0.4 s per knock on the serial link** (and the 0.3 s before it on
   the board) are the firmware's figures, not a measurement of this
   program. Whether the laptop keeps up with 1281 lines
   in 0.4 s is shown only by replay at that spacing.
5. **Knocks at the training points** are the default of `live-eval`. The
   number it gives is then optimistic for positions between them; see
   "Which points".
6. **A knock that an accelerometer triggered** (`no_piezo`) is answered by
   the accelerometer-only methods, although the recorder stores no such
   knock and so none was in the training data. Its window is cut around
   another moment (the first sample over 300 mg instead of the piezo
   trigger). Whether its amplitudes compare has not been checked; the note
   "no piezo rows: accelerometers only" marks such an estimate. The present
   firmware (pull request #49) no longer sends such knocks: only the first
   version did.
7. **Loading on another machine.** The model is fitted again at every load
   and checked against stored answers. On the laptop the difference was 0
   for every method. Another library version may give a difference above
   the limit; the program then refuses the model and asks for a new
   training run.
8. **The simulator is not the synthetic generator.** `--sim` knocks come
   from `kc_sim.py`, whose made-up plate differs from that of
   `locate synth`. A model trained on one and tried on the other shows that
   the programs run; its error means nothing.
