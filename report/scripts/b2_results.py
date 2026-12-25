#!/usr/bin/env python3
"""Numbers and plot data of the Benchmark 2 results (sections 8, 10 and 11).

Reads the output directory of `locate evaluate` (predictions.npz and
results.json; the directory is not in the repository) and the reduced live
result in slides/final/data/b2/live_eval.json. Writes small CSV files to
report/figures/plotdata/ and prints every derived number the text quotes.
Nothing is fitted here: all errors are distances between stored estimates and
stored labels. No session name is written.

    uv run --project host python report/scripts/b2_results.py data/locate/final
                                                    (from the repository root)
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "host" / part) for part in ("locate", "bench", "live")]
import plate  # noqa: E402  (host/locate)
import splits  # noqa: E402

OUT = REPO / "report" / "figures" / "plotdata"
LIVE = REPO / "slides" / "final" / "data" / "b2" / "live_eval.json"
METHODS = ["floor", "b1", "2a", "2b", "2b+gains", "2c", "2d-knn", "2d-gp", "2d-mlp"]
LPO = "leave-points-out"
PERSON = "leave-person-out"


def write_csv(name: str, header: list[str], rows: list[list[object]]) -> None:
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    print(f"wrote {name}: {len(rows)} rows")


def column(method: str) -> str:
    return method.replace("+", "_").replace("-", "_")


def kind(x: float, y: float) -> str:
    if (plate.test_grid() == (x, y)).all(axis=1).any():
        return "grid"
    return "border" if abs(y) > 8 or abs(x) > 12 else "between"


def med(e: np.ndarray) -> str:
    return f"{np.nanmedian(e):.2f}" if len(e) else "-"


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    source = Path(sys.argv[1])
    data = np.load(source / "predictions.npz")
    results = json.loads((source / "results.json").read_text(encoding="utf-8"))
    if results["synthetic"]:
        sys.exit("synthetic data: refused")
    xy = data["xy_cm"]
    tested = {s: data[f"tested/{s}"] for s in results["splits"]}
    err = {(s, m): np.linalg.norm(data[f"xy/{s}/{m}"] - xy, axis=1) for s in tested for m in METHODS}

    # The stored summary must come out again.
    for (s, m), e in err.items():
        stated = results["splits"][s]["methods"][m]["metrics"]["median_cm"]
        assert abs(np.nanmedian(e[tested[s]]) - stated) < 1e-9, (s, m)

    main_set = tested[LPO]
    points, number = np.unique(np.round(xy * 10).astype(int), axis=0, return_inverse=True)
    points, number = points / 10.0, number.reshape(-1)
    dop = plate.geometry_factor(points)

    # ---- distance of each left-out point to the nearest trained point
    rows = np.flatnonzero(main_set)
    folds = splits.point_folds(rows, number, results["config"]["folds"], results["config"]["seed"])
    assert [len(te) for _, te in folds] == [f["test_knocks"] for f in results["splits"][LPO]["methods"]["floor"]["folds"]]
    nearest = np.full(len(points), np.nan)
    for train, test in folds:
        trained = points[np.unique(number[train])]
        for k in np.unique(number[test]):
            nearest[k] = np.linalg.norm(trained - points[k], axis=1).min()

    write_csv(
        "b2_points.csv",
        ["x_cm", "y_cm", "kind", "knocks", "dop", "nearest_trained_cm", *(f"median_{column(m)}" for m in METHODS)],
        [
            [x, y, kind(x, y), int((main_set & (number == k)).sum()), f"{dop[k]:.3f}", f"{nearest[k]:.2f}"]
            + [f"{np.nanmedian(err[LPO, m][main_set & (number == k)]):.2f}" for m in METHODS]
            for k, (x, y) in enumerate(points)
        ],
    )

    live = json.loads(LIVE.read_text(encoding="utf-8"))
    trials = live["trials"]
    live_err = np.array([t["error_cm"] for t in trials])
    write_csv(
        "b2_live.csv",
        ["x_cm", "y_cm", "est_x_cm", "est_y_cm", "error_cm"],
        [[t["x_cm"], t["y_cm"], t["est_x_cm"], t["est_y_cm"], t["error_cm"]] for t in trials],
    )

    curves = {column(m): err[LPO, m][main_set] for m in METHODS}
    for s, name in (("random", "gp_random"), (PERSON, "gp_person"), ("robust:later", "gp_later")):
        curves[name] = err[s, "2d-gp"][tested[s]]
    curves["live"] = live_err
    share = np.arange(0, 101)
    write_csv(
        "b2_cdf.csv",
        ["share_pct", *curves],
        [[int(p), *(f"{np.nanpercentile(e, p):.3f}" for e in curves.values())] for p in share],
    )

    # ---- printed numbers
    print("\npoints:", {k: sum(kind(x, y) == k for x, y in points) for k in ("grid", "between", "border")})
    limit = np.abs(plate.SENSOR_POS_CM).max(axis=0) + 0.01
    inside = (np.abs(xy) <= limit).all(axis=1)
    ins, outs = main_set & inside, main_set & ~inside
    print(f"inside the sensor rectangle: {len(np.unique(number[ins]))} points, {ins.sum()} knocks;"
          f" outside: {len(np.unique(number[outs]))} points, {outs.sum()} knocks")
    print("unseen points: median inside / outside, share within 2 cm, points with a median <= 2 cm")
    for m in METHODS:
        e = err[LPO, m]
        per = np.array([np.nanmedian(e[main_set & (number == k)]) for k in range(len(points))])
        print(f"  {m:9s} {med(e[ins])} / {med(e[outs])}   {100 * np.sum(e[main_set] <= 2) / main_set.sum():.1f} %   {(per <= 2).sum()}")
    for s in tested:
        e = err[s, "2d-gp"][tested[s]]
        print(f"2d-gp {s}: within 2 cm {100 * np.sum(e <= 2) / len(e):.1f} %, largest {np.nanmax(e):.2f} cm")

    gp = err[LPO, "2d-gp"]
    print("\n2d-gp, unseen points, by distance to the nearest trained point:")
    for lo, hi in ((0, 2.5), (2.5, 3.5), (3.5, 9)):
        ks = np.flatnonzero((nearest > lo) & (nearest <= hi))
        q = main_set & np.isin(number, ks)
        a, b = q & inside, q & ~inside
        print(f"  {nearest[ks].min():.2f}-{nearest[ks].max():.2f} cm: {len(ks)} points, {q.sum()} knocks, median {med(gp[q])}"
              f" (inside {med(gp[a])}, {a.sum()} knocks; outside {med(gp[b])}, {b.sum()} knocks)")
    area = main_set & (np.abs(xy) <= (10.01, 8.01)).all(axis=1)
    print(f"  |x| <= 10, |y| <= 8 (the area of the live test): {len(np.unique(number[area]))} points, {area.sum()} knocks, median {med(gp[area])}")
    corners = [float(np.nanmedian(gp[main_set & (number == k)])) for k, p in enumerate(np.abs(points)) if tuple(p) in ((12, 8), (14, 9))]
    print("  corner points (12, 8) and (14, 9):", sorted(round(c, 1) for c in corners))

    print("\nBenchmark 1 rule, knocks in the left or right column of cells that it puts in the opposite column:")
    b1 = data[f"xy/{LPO}/b1"]
    for name, sign in (("left", -1), ("right", 1)):
        q = main_set & (sign * xy[:, 0] > 5)
        print(f"  {name}: {(q & (sign * b1[:, 0] < -5)).sum()} of {q.sum()}")

    # The order of the knocks is that of the sessions in results.json.
    who = np.concatenate([np.full(session["knocks"], session["person"]) for session in results["sessions"]])
    assert len(who) == len(xy)
    grid = np.array([kind(x, y) == "grid" for x, y in points])[number]
    e = err[PERSON, "2d-gp"]
    print("\n2d-gp, unseen person:")
    for tag, other in (("A", "B"), ("B", "A")):
        q = main_set & (who == tag)
        print(f"  trained on {other}, tested on {tag}: {q.sum()} knocks, median {med(e[q])}"
              f" (grid points {med(e[q & grid])}, {(q & grid).sum()} knocks; other points {med(e[q & ~grid])}, {(q & ~grid).sum()} knocks)")

    def ranks(v: np.ndarray) -> np.ndarray:
        order = np.unique(v, return_inverse=True, return_counts=True)
        ends = np.cumsum(order[2])
        return (ends - (order[2] - 1) / 2)[order[1]]

    per_2c = np.array([np.nanmedian(err[LPO, "2c"][main_set & (number == k)]) for k in range(len(points))])
    print(f"\ndilution of precision at the {len(points)} points: median {np.median(dop):.2f}, {dop.min():.2f} to {dop.max():.2f};"
          f" rank correlation with the error of 2c {np.corrcoef(ranks(dop), ranks(per_2c))[0, 1]:.2f}")

    n = len(live_err)
    ordered = np.sort(live_err)
    # distribution-free 95 % interval of the median: order statistics
    from math import comb

    k = 0
    while 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n <= 0.05:
        k += 1
    print(f"live: {n} knocks at {len({(t['x_cm'], t['y_cm']) for t in trials})} points, median {np.median(live_err):.2f},"
          f" 95 % interval of the median {ordered[k - 1]:.2f} to {ordered[n - k]:.2f}; within 2 cm {(live_err <= 2).sum()}")
    lp = np.array([[t["x_cm"], t["y_cm"]] for t in trials])
    d = np.linalg.norm(lp[:, None] - points[None], axis=2).min(axis=1)
    print(f"  distance to the nearest trained point: {d.min():.2f} to {d.max():.2f} cm")


if __name__ == "__main__":
    main()
