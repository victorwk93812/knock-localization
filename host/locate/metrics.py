"""Error metrics of proposal section 7.3 for Benchmark 2.

All distances in cm. A knock without an estimate (NaN) is left out of the
error statistics and counted in `no_estimate`; both numbers are always
reported together, because a method could otherwise look good by answering
only the easy knocks.
"""

from __future__ import annotations

import numpy as np

import plate as geometry


def summarize(predicted: np.ndarray, truth: np.ndarray) -> dict:
    """Mean, median and 90th-percentile error, derived zone accuracy and the
    share of knocks without an estimate.

    `zone_accuracy` is over the knocks that have an estimate (the zone of the
    estimate against the zone of the label); `zone_accuracy_all` counts a
    knock without an estimate as wrong.
    """
    predicted, truth = np.asarray(predicted, dtype=float), np.asarray(truth, dtype=float)
    n = len(truth)
    error = np.linalg.norm(predicted - truth, axis=1)
    have = np.isfinite(error)
    out = {
        "knocks": int(n),
        "estimated": int(have.sum()),
        "no_estimate": int(n - have.sum()),
        "no_estimate_share": float(1 - have.mean()) if n else float("nan"),
        "mean_cm": float("nan"),
        "median_cm": float("nan"),
        "p90_cm": float("nan"),
        "zone_accuracy": float("nan"),
        "zone_accuracy_all": float("nan"),
    }
    if have.any():
        right = geometry.zone_of(predicted[have]) == geometry.zone_of(truth[have])
        out.update(
            mean_cm=float(error[have].mean()),
            median_cm=float(np.median(error[have])),
            p90_cm=float(np.percentile(error[have], 90)),
            zone_accuracy=float(right.mean()),
            zone_accuracy_all=float(right.sum() / n),
        )
    return out


def per_point(predicted: np.ndarray, truth: np.ndarray) -> list[dict]:
    """Error per test point (knocks with the same label, to 0.1 cm): count,
    knocks without estimate, mean and median error, and the bias (mean
    estimate minus label)."""
    predicted, truth = np.asarray(predicted, dtype=float), np.asarray(truth, dtype=float)
    keys = np.round(truth * 10).astype(np.int64)
    rows = []
    for key in np.unique(keys, axis=0):
        at = (keys == key).all(axis=1)
        error = np.linalg.norm(predicted[at] - truth[at], axis=1)
        have = np.isfinite(error)
        row = {
            "x_cm": float(key[0]) / 10,
            "y_cm": float(key[1]) / 10,
            "knocks": int(at.sum()),
            "no_estimate": int((~have).sum()),
            "mean_cm": float("nan"),
            "median_cm": float("nan"),
            "bias_x_cm": float("nan"),
            "bias_y_cm": float("nan"),
        }
        if have.any():
            bias = (predicted[at][have] - truth[at][have]).mean(axis=0)
            row.update(
                mean_cm=float(error[have].mean()),
                median_cm=float(np.median(error[have])),
                bias_x_cm=float(bias[0]),
                bias_y_cm=float(bias[1]),
            )
        rows.append(row)
    return rows


def quantization_floor(samples_per_axis: int = 600) -> float:
    """Mean error of a perfect zone classifier for knocks spread evenly over
    the plate: mean distance from a point of a cell to the cell centre
    (midpoint rule over one cell). About 3.2 cm for 10 x 6.67 cm cells."""
    n = samples_per_axis
    u = (np.arange(n) + 0.5) / n - 0.5
    x, y = np.meshgrid(u * geometry.CELL_CM[0], u * geometry.CELL_CM[1])
    return float(np.hypot(x, y).mean())
