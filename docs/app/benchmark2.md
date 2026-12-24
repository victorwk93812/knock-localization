# Benchmark 2 offline: from recorded knocks to results

`host/locate` turns recorded knock sessions into the numbers and figures the
report needs for Benchmark 2 of `Final_Proposal_v2_EN.md` (§6 methods, §7
evaluation): where on the plate did the knock land, in cm.

> **Status on 24 December 2026: evaluated on recorded knocks, offline and live.**
> 1705 knocks by two people (A and B), recorded on 23 and 24 December, and a
> live run of 60 knocks. The results are in [Results](#results-24-december-2026).
> Numbers further down that are marked synthetic come from the generator,
> which is built from the same models the methods assume; they show that the
> code does what it says and nothing about the plate.
> Recording step by step: [benchmark2-guide.md](benchmark2-guide.md).

> **The live part** (store a fitted method, show the knock position in a
> window, measure the error at known points) is on its own page:
> [`benchmark2-live.md`](benchmark2-live.md). Two options of `evaluate` came
> with it: `--imu-only` runs only the methods that use the accelerometer
> amplitudes alone (`b1`, `2a`, `2b`, `2b+gains` and the new rows
> `2d-knn-imu`, `2d-gp-imu`, `2d-mlp-imu`: the regressions of 2d restricted to
> the nine amplitudes), and `--methods` also takes those three names, so that
> e.g. `--methods 2d-knn,2d-knn-imu` puts both in one table. The default
> table is unchanged.

## Results (24 December 2026)

Main set: 1530 knocks in 4 sessions, persons A (1005) and B (525), 71 points.
Set `later`: 175 knocks by A on the 35 grid points, the next morning.
Fingertip, medium force. **Median error in cm (90th percentile):**

| Method | known points (`random`) | unseen points (`leave-points-out`) | unseen person (`leave-person-out`) | next morning (`robust:later`) |
|---|---|---|---|---|
| `floor` | 2.83 (4.6) | 2.83 (4.6) | 2.83 (4.6) | 3.33 (4.8) |
| `b1` | 4.22 (16.0) | 4.22 (16.0) | 4.22 (16.0) | 4.22 (18.0) |
| `2a` | 4.04 (10.4) | 4.10 (10.5) | 4.10 (10.2) | 3.77 (11.5) |
| `2b` | 4.90 (11.3) | 4.91 (11.2) | 4.89 (11.3) | 4.56 (10.8) |
| `2b+gains` | 4.35 (10.1) | 4.40 (10.3) | 4.35 (10.1) | 4.31 (9.8) |
| `2c` | 5.58 (11.6) | 5.57 (11.6) | 5.13 (11.7) | 5.33 (11.7) |
| `2d-knn` | 1.08 (3.1) | 2.85 (5.7) | 1.85 (4.9) | 1.37 (4.4) |
| `2d-gp` | 1.03 (2.5) | 2.64 (6.2) | 1.86 (5.3) | 1.32 (2.9) |
| `2d-mlp` | 1.08 (2.8) | 2.74 (6.1) | 2.17 (5.8) | 1.10 (3.0) |

`floor` is a perfect zone answer, `b1` is Benchmark 1. At most 0.1 % of the
knocks have no estimate.

**Live** (`locate live-eval`, 24 December, person A, one run): `2d-gp` fitted
on the 1530 main knocks, 60 knocks at 30 positions that are in no training
set. Median 1.32 cm, mean 1.73, 90th percentile 3.60, largest 4.82; 68.3 %
within 2 cm; every knock got an estimate. From the first line of a knock to
its estimate on the screen: 458.5 ms in the median.

**Against the target of 2 cm:**

- Live, at new positions between trained ones: **met** (one person, one run).
- Offline with whole points left out, the stricter test: 2.64 cm, **not met**.
- The likely reason for the difference, not measured separately:
  leave-points-out removes a fifth of all points at once, so the model often
  has to reach further and, at the border, beyond its data (corner points left
  out: 4.4 to 8.4 cm). The live positions all have a trained point at most
  2 cm away.

**What helped.** Learned methods that read both kinds of sensor; the others
stay at 4.1 to 5.6 cm on unseen points. More knocks at the same points did not
help on unseen points (`2d-gp`: 70 knocks at 35 points 4.04 cm, 525 knocks at
the same points 3.87 cm); more positions did (59 points: 2.59 cm). The points
are then also closer together, which makes the test easier.

**Limits.** Nobody but A and B has been recorded; "unseen person" is A against
B, both ways. One tool and one force. The live run is one run by a person the
model knows. The sessions of 24 December that lack accelerometer I5 are not
in these numbers. The recordings and the model file (`model-final.npz`) are
not in the repository; the reduced results are in `slides/final/data/b2/`.

## Run it

From `host/`, after `uv sync` once:

```sh
uv run python -m locate evaluate ../data/collect/<stamp>_<set>... --out ../data/locate/<run>
```

Give session directories, or one directory that holds them. That one command
loads the sessions, computes the features from the raw windows, evaluates
every method on every split and writes all outputs. It prints the tables as
well. Nothing is cached: change an option and run again.

Without real sessions:

```sh
uv run python -m locate synth --out ../data/collect-synthetic       # writes SYNTHETIC sessions
uv run python -m locate evaluate ../data/collect-synthetic --out ../data/locate/synthetic
```

| Option | Meaning | Default |
|---|---|---|
| `--gains` | Per-sensor gains c_0…c_8 from T7: nine comma-separated numbers or a JSON file | all 1 |
| `--band LOW HIGH` | Band-pass (Hz) before the onset search | off (raw samples) |
| `--times onset\|xcorr` | Arrival times for 2c and 2d: threshold onsets or cross-correlation | `onset` |
| `--onset-k-sigma`, `--onset-min-counts` | Onset threshold: max(k·σ, minimum) | 8, 6 (as t10) |
| `--onset-guard` | Pre-trigger samples in which an onset may already lie. At most half of the pre-trigger samples: with the 100 that `knock_collect` records, a larger value acts as 50 | 50 |
| `--main-set` | `set` of the sessions to train on | `main` |
| `--folds`, `--seed` | Folds of the random and leave-points-out splits; seed of folds and models | 5, 0 |
| `--methods` | Comma-separated subset of `floor,b1,2a,2b,2b+gains,2c,2d-knn,2d-gp,2d-mlp` | all |
| `--include-rejected` | Also use knocks whose `accepted` is False | off |
| `--no-plots` | Skip the PNGs | off |

`uv run python -m locate features <sessions> --out file.npz` writes only the
features and prints how many sensors were missing or saturated and how many
piezo channels had no onset or clipped. Look at that summary first on a new
recording.

## Input: dataset format version 1

One directory per session with `session.json` and `knocks.npz`, as the
recorder writes them. The loader (`knockset.py`) checks `format_version`, the
presence, shape and type of every array, and refuses anything else with a
message that names the session and the array. Sessions with different window
lengths or rates cannot be combined. Knocks with `accepted` False are dropped
and counted.

Two things the format leaves open, and what the loader does:

- **Which point is which across sessions.** `point_id` is an index into its
  own session's point list. The loader does not read the point list; knocks
  whose labels `xy_cm` agree to 0.1 cm are the same knock point, in every
  session. Leave-points-out groups by that.
- **Names of the sets.** The training set is the sessions whose `set` is
  `main` (`--main-set`). Every other `set` value is a robustness set.

## Features (`features.py`)

| Feature | Definition |
|---|---|
| A_i | max over the window of \|a_i(t) − g_i\|, g_i = mean of the pre-trigger samples: the firmware's `peak_dynamic`. Multiplied by c_i |
| z peak, energy | max \|z − g_z\|; sum over the window of \|a − g\|² |
| saturated | an axis at 15.5 g or more (the firmware's limit): that A_i is too small |
| onset | `capture.onset_position`: first of three samples in a row beyond max(8σ, 6 counts) on one side of the baseline, interpolated; one-sample spikes are neither an onset nor part of σ. In µs relative to the trigger, with 2.5 µs × channel for the scan |
| cross-correlation times | best-matching lag for each pair of channels over the first millisecond, solved for four times with mean zero (`--times xcorr`) |
| peak, clipped | largest deviation from the baseline after a 3-point median; `clipped` if any sample is 0 or 4095 |
| band energy | energy in 2–8 kHz after the baseline |

Missing values are NaN and stay NaN. A sensor with any NaN sample in its
window is missing for that knock.

**A clipped peak is not an amplitude.** A hard knock reaches 0 or 4095 by
design (`docs/bench/STATUS.md`). `Features.piezo_peak` then holds a lower
bound and `piezo_clipped` is True; `Features.piezo_amplitude()` gives NaN
there. Method 2d uses the lower bound together with a 0/1 "clipped" column
per channel, so the model is told (`clipped="censor"`); with
`clipped="nan"` a clipped peak is missing and the knock gets no estimate from
a model that uses piezo amplitudes. The band energy of a clipped channel is a
lower bound too and is not used by any method yet.

## Methods (`methods.py`)

All share `fit(train)` and `predict(knocks)`. `predict` returns NaN for a
knock it cannot place. Everything tuned is tuned in `fit`, on training
knocks only.

| Row | Method | Tuned on the training knocks | Without some input |
|---|---|---|---|
| `floor` | A perfect zone classifier: centre of the cell the label is in. Reads the label; a reference line | — | — |
| `b1` | Benchmark 1: largest c_i·A_i → centre of that cell (no crosstalk guard, so every knock gets a zone) | — | missing sensors take no part |
| `2a` | Σ w_i r_i / Σ w_i, w_i = (c_i A_i)^p | p, from 0.5 to 8 in steps of 0.25 | missing sensors are left out of the sums (this shifts the estimate) |
| `2b` | A_i = S ρ_i^(−1/2) e^(−αρ_i), ρ_i = √(d_i² + ρ₀²); per knock least squares on log A_i, S eliminated | α, ρ₀ | missing, zero and saturated sensors left out; fewer than 4 left → no estimate |
| `2b+gains` | The same, with one log-gain per sensor fitted too | α, ρ₀, nine offsets | as 2b |
| `2c` | t_j = t₀ + \|r − p_j\| / v_eff over the discs with an arrival time, t₀ eliminated | v_eff: one straight line through all training arrivals, fitted twice (the second time without outliers) | 3 arrivals: still an estimate, without redundancy; fewer → none |
| `2d-knn`, `2d-gp`, `2d-mlp` | Regression on log(A_i/ΣA), arrival times minus their mean, log(peak_k/Σpeak) and the clipped flags | k of the k-NN by cross-validation over whole knock points; GP kernel by marginal likelihood; input scaling | a column missing in all training knocks is left out; then a knock with a missing value gets no estimate, and such a training knock is not used |

2b and 2c search a 1 cm grid over the plate for their starting point and
refine it with `scipy.optimize.least_squares`, inside the plate.

**Not done:** the stretch goal (2b/2c estimates as extra inputs of 2d).

## Splits (`splits.py`)

| Split | Train | Test |
|---|---|---|
| `random` | 4 of 5 folds of the main set's knocks | the fifth; every knock once |
| `leave-points-out` | the knocks of 4/5 of the knock points | the other points; no point is on both sides |
| `leave-person-out` | the main set without one person | that person; one fold per person |
| `robust:<set>` | the whole main set | every knock of that other set |

Seeds are fixed (`--seed`). If no session has the main set's name, the first
three splits use all knocks and the output says so. A split that cannot be
formed (one person only, no other set) is listed under "Splits not formed".

## Outputs

In the `--out` directory:

- `results.md`: three tables, method × split. Error as **median / mean /
  90th percentile** in cm; derived zone accuracy (the cell of the estimate
  against the cell of the label, over knocks that have an estimate); knocks
  without an estimate in %. Read the last table with the first: a method
  that only answers easy knocks would look good in the first alone.
- `results.json`: the same, plus per split and method the error at every
  test point (mean, median, bias vector, count), what `fit` chose in every
  fold (p, α, ρ₀, v_eff and its residual, k, GP kernel, columns left out,
  training knocks left out, fit warnings), failures, the feature summary,
  the configuration and the sessions used. NaN is written as `null`.
- `predictions.npz`: `xy_cm` (labels), `xy/<split>/<method>` (estimates; NaN
  where not tested or no estimate), `tested/<split>`.
- `heatmap_<split>.png`: mean error at each knock point, one panel per
  method, one colour scale. An empty square with a cross: no estimate there.
- `cdf_<split>.png`: share of knocks with at most a given error. A curve
  that ends below 100 % has knocks without estimate. Grey: `floor`, `b1`.
- `scatter_<split>.png`: every estimate as a dot; a line from each knock
  point to the mean of its estimates (the bias).

The quantization floor of Benchmark 1 comes out of the code: 3.23 cm mean for
knocks spread evenly over the plate (`metrics.quantization_floor`, also
reproduced by the `floor` method on random positions in the tests). On the
7 × 5 test grid the same classifier has a mean of 3.03 cm and a median of
3.33 cm: that is the `floor` row of every table.

A method that raises an error in one fold does not stop the run: its knocks
count as "no estimate", and the error is listed in `results.json` and under
"Failures" in `results.md`.

## The numbers that are guesses

Each is a named parameter with a comment, in `features.FeatureConfig` or on
the method:

| Parameter | Value | Why it is a guess |
|---|---|---|
| Onset threshold | max(8σ, 6 counts), 3 samples | The values of t10; never checked on knocks on the plate. A weak, far channel crosses later than a strong, near one |
| `onset_guard` | 50 samples (0.5 ms), the value of `capture.ONSET_GUARD_SAMPLES` | The trigger fires at 60 counts, the onset threshold is lower, so the first onset is before the trigger. Measured on taps on the bench on 10 December 2026: at most 39 samples earlier. Not measured on the assembled plate |
| Band-pass | off; `--band 2000 8000` for the proposal's band | Whether filtering helps, and which band. The filter is causal on purpose: a zero-phase filter spreads the burst backwards and moves the first arrival |
| v_eff | one number, fitted | Bending waves are dispersive (speed ∝ √f); the front spreads with distance. One speed is the proposal's model, not the plate's |
| Cross-correlation window, largest lag | 1 ms, 2.8 ms | Bursts at two discs differ in shape; an echo follows 0.1–0.2 ms after the direct wave |
| 2b needs ≥ 4 sensors, 2c ≥ 3 arrivals | | Fewer would still give a number, a poor one |
| k grid, GP kernel, MLP size | 1…27; RBF + white noise; 32 + 16 units | Reasonable for about 500 knocks; used unchanged for the results above, not tuned on them |
| k of the k-NN is chosen for unseen points | | It is tuned with whole points held out, in every split. For the random split a smaller k would do better |

## Synthetic data (`synthetic.py`)

The generator writes sessions in the dataset format from the methods' own
models: accelerometer amplitudes from the decay law of 2b (with per-sensor
gain error, noise, an optional crude mode term, an optional missing sensor),
piezo bursts that start at distance / v (with noise, one-sample spikes at the
rate measured in t09, clipping, the scan skew, one echo per edge). The plate
it describes does not exist. No dispersion, no real modes, no feet, no
cables.

What a run on the `full` preset (945 knocks: two people on the main set,
sets soft / hard / pen / third person) looked like, **synthetic, leave-points-out,
median error**: floor 3.33 cm, b1 3.33, 2a 2.25, 2b 0.98, 2b+gains 0.77,
2c 0.50, 2d-knn 2.50, 2d-gp 0.56, 2d-mlp 1.27; no knock without estimate.
The order of 2b, 2c and 2d here is a property of the generator. The one thing
in it that should carry over is the contrast the proposal's §7.2 is about:
k-NN is at 0.97 cm in the random split and 2.50 cm on unseen points.

## What is unverified

- **Other people, tools and forces.** Recorded so far: two people, fingertip,
  medium force.
- **Why the live error and the leave-points-out error differ.** See
  [Results](#results-24-december-2026); the reason given there is likely, not
  measured.
- **The onset on real knocks**: threshold, guard, band, and whether the first
  arrival can be told from the echo of the short edge 2 cm behind each disc.
- **One v_eff.** Look at `v_eff_m_s` and `residual_us` per fold in
  `results.json`, and at the 2c heat map: a pattern that grows with distance
  from the discs would point at dispersion.
- **The decay law of 2b.** The proposal expects it to be biased, because the
  plate rings in a few modes below 200 Hz. The scatter figure shows the bias
  per point.
- **How clipped piezo peaks should be used.** The censor-and-flag encoding in
  2d is a choice, not a result.
- **Gains.** With `--gains` left at 1, `2b+gains` shows what a calibration
  would be worth; it is not a substitute for T7.
- **Sessions with a sensor that drops out part of the time.** Handled (the
  knock gets no estimate from 2d, 2a and 2b leave the sensor out) and tested
  on constructed data only.
