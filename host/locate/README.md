# Benchmark 2 (`host/locate`)

**Offline:** from recorded knock sessions to the tables and figures of
Benchmark 2 (continuous (x, y), proposal §6 and §7): features, the
Benchmark 1 baseline, methods 2a–2d, four kinds of split, metrics, PNGs.
Full description (what each output means, which numbers are guesses, what is
unverified): [`docs/app/benchmark2.md`](../../docs/app/benchmark2.md).

**Live:** `train` stores a fitted method, `live` shows the position of every
knock from the `knock_collect` stream, `live-eval` measures the error at
known points. Full description:
[`docs/app/benchmark2-live.md`](../../docs/app/benchmark2-live.md).

Laptop only. Only `live` and `live-eval` with `--port` touch the board, and
they only read its serial port.

> Synthetic results prove the code, not the method. Every result says whether
> its sessions were recorded from the board: `synthetic` is true if any was
> generated, simulated or replayed, false if all came from a serial port,
> null if `session.json` does not tell (`knockset.synthetic_mark`).

On recorded knocks (24 December 2026): `2d-gp` has a median error of 1.32 cm
live at new positions between trained ones, and 2.64 cm offline with whole
points left out. Table and limits:
[Results](../../docs/app/benchmark2.md#results-24-december-2026).

## Run

From `host/`, after `uv sync` once:

```sh
# real sessions: one command from sessions to all tables and figures
uv run python -m locate evaluate ../data/collect/<session>... --out ../data/locate/<run>
uv run python -m locate evaluate ../data/collect --out ../data/locate/<run>     # every session in the directory

# SYNTHETIC sessions to try it on (6 sessions, 945 knocks)
uv run python -m locate synth --out ../data/collect-synthetic
uv run python -m locate evaluate ../data/collect-synthetic --out ../data/locate/synthetic

# only the features, as one .npz, with a summary of what is missing or clipped
uv run python -m locate features ../data/collect/<session> --out ../data/locate/features.npz
```

The live part (every option: `docs/app/benchmark2-live.md`):

```sh
uv run python -m locate train ../data/collect/<session>... --method 2d-knn-imu --out ../data/locate/model.npz
uv run python -m locate live --port /dev/ttyACM0 --model ../data/locate/model.npz
uv run python -m locate live-eval --port /dev/ttyACM0 --model ../data/locate/model.npz --person A
uv run python -m locate live --sim --model <model>                      # no board: click on the plate
uv run python -m locate to-log <session> --out <dir>                    # a session as a log to replay
uv run python -m locate live-eval --replay <dir>/raw.log --model <model>
```

Options of `evaluate` (and `features`): `--gains` (c_0…c_8 from T7),
`--band LOW HIGH` (band-pass before the onset search), `--times onset|xcorr`,
`--onset-k-sigma`, `--onset-min-counts`, `--onset-guard`, `--main-set`,
`--folds`, `--seed`, `--methods`, `--imu-only`, `--no-plots`,
`--include-rejected`.
The full synthetic set takes about a minute; at most 4 threads are used.

## Files

| File | Content |
|---|---|
| `knockset.py` | Loader for dataset format version 1 (checks every array, concatenates sessions, attaches person / tool / force / set) |
| `synthetic.py` | Generator of **synthetic** sessions in the same format |
| `features.py` | A_i, z peak, window energy; piezo onset, cross-correlation times, peak, clipped flag, band energy |
| `plate.py` | Positions (taken from `live/protocol.py` and `bench/capture.py`), zone of a point, geometry factor of 2c |
| `methods.py` | `Floor`, `Benchmark1`, `Centroid` (2a), `AmplitudeModel` (2b), `Tdoa` (2c), `Regression` (2d): `fit(train)`, `predict(knocks)` |
| `splits.py` | Random, leave-points-out, leave-one-person-out, main → robustness set |
| `metrics.py` | Mean / median / 90th percentile, derived zone accuracy, error per point, share without estimate |
| `evaluation.py` | Runs everything, writes `results.json`, `results.md`, `predictions.npz` |
| `figures.py` | Error heat map, error CDF, estimate scatter per split |
| `trained.py` | `train`, `save`, `load`: a fitted method in a model file (plain arrays; fitted again and checked at load) |
| `live_estimate.py` | One knock of the stream → position, or the reason why there is none |
| `live_app.py`, `live_view.py` | `live`: state, terminal mode, window |
| `live_eval.py` | `live-eval`: the guided run (a recorder session with an estimate), replay, score, figures |
| `knock_stream.py` | `to-log`: a session as firmware lines |
| `locate_cli.py`, `__main__.py` | The command line |

The modules are flat, like `bench/` and `live/` (`pythonpath` in
`pyproject.toml`). The live part imports the line parser, the session logic
and the window of `host/collect`. Tests: `host/tests/test_locate_*.py`, about
40 s.

## Adding a method

Subclass `methods.Method`, set `name`, implement `fit(train)` (tune only on
`train`) and `predict(knocks)` returning (N, 2) in cm with NaN rows where
there is no estimate, and add it to `methods.default_methods`. Set `inputs`
to what `predict` reads (`"imu"`, `"tdoa"`, `"piezo_amp"`); `train` and
`live` then work with it without further changes.
