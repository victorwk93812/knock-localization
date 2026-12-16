# Benchmark 2 offline (`host/locate`)

From recorded knock sessions to the tables and figures of Benchmark 2
(continuous (x, y), proposal §6 and §7): features, the Benchmark 1 baseline,
methods 2a–2d, four kinds of split, metrics, PNGs. Laptop only; nothing here
talks to the board.

The full description (what each output means, which numbers are guesses, what
is unverified) is in [`docs/app/benchmark2.md`](../../docs/app/benchmark2.md).

> **No real session has been through this code yet.** It was written against
> dataset format version 1 and a synthetic generator. Synthetic results prove
> the code, not the method.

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

Options of `evaluate` (and `features`): `--gains` (c_0…c_8 from T7),
`--band LOW HIGH` (band-pass before the onset search), `--times onset|xcorr`,
`--onset-k-sigma`, `--onset-min-counts`, `--onset-guard`, `--main-set`,
`--folds`, `--seed`, `--methods`, `--no-plots`, `--include-rejected`.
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
| `locate_cli.py`, `__main__.py` | The command line |

The modules are flat, like `bench/` and `live/` (`pythonpath` in
`pyproject.toml`). Tests: `host/tests/test_locate_*.py`, about 20 s.

## Adding a method

Subclass `methods.Method`, set `name`, implement `fit(train)` (tune only on
`train`) and `predict(knocks)` returning (N, 2) in cm with NaN rows where
there is no estimate, and add it to `methods.default_methods`.
