"""Figures of the evaluation, written without a display (Agg).

Per split:

    heatmap_<split>.png   mean error at every tested knock point, one panel
                          per method, one colour scale for all panels
    cdf_<split>.png       share of knocks with an error up to x, per method
    scatter_<split>.png   where the estimates fall: every estimate as a dot
                          and, per knock point, a line from the point to the
                          mean estimate

Figures of synthetic data say so in their title.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

import capture
import plate as geometry

#: Categorical colours in fixed order; a panel never shows more than three
#: methods besides the grey reference lines.
SERIES = ("#257de0", "#f47230", "#00b894")
REFERENCE = "#898781"
#: One hue, light to dark, for the error magnitude.
ERROR_RAMP = ("#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e")
#: Rows that are reference lines, not methods of Benchmark 2.
REFERENCE_METHODS = ("floor", "b1")
#: Panels of the CDF figure: (title, name prefixes).
FAMILIES = (("Amplitude: 2a, 2b", ("2a", "2b")), ("Arrival times: 2c", ("2c",)), ("Regression: 2d", ("2d",)))


def _pyplot():
    return capture._pyplot(False)  # the project's plot style; Agg backend


def _title(fig, text: str, results: dict) -> None:
    if results["synthetic"]:
        text += "\nSYNTHETIC DATA: proves the code, not the method"
    fig.suptitle(text, x=0.01, ha="left", fontsize=10, fontweight="bold")


def _plate(ax) -> None:
    """Plate outline, cell lines, sensors (+) and discs (o), all recessive."""
    from matplotlib.patches import Rectangle

    hx, hy = geometry.HALF_CM
    ax.add_patch(Rectangle((-hx, -hy), 2 * hx, 2 * hy, fill=False, edgecolor=capture.AXIS, linewidth=1.0, zorder=1))
    for k in (1, 2):
        ax.plot([-hx + k * geometry.CELL_CM[0]] * 2, [-hy, hy], color=capture.GRID, linewidth=0.6, zorder=1)
        ax.plot([-hx, hx], [-hy + k * geometry.CELL_CM[1]] * 2, color=capture.GRID, linewidth=0.6, zorder=1)
    ax.plot(*geometry.SENSOR_POS_CM.T, "+", color=capture.MUTED, markersize=5, markeredgewidth=0.8, zorder=4)
    ax.plot(*geometry.PIEZO_POS_CM.T, "o", markerfacecolor="none", color=capture.MUTED, markersize=7, markeredgewidth=0.8, zorder=4)
    ax.set_xlim(-hx - 1, hx + 1)
    ax.set_ylim(-hy - 1, hy + 1)
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xticks([-15, -5, 5, 15])
    ax.set_yticks([-10, 0, 10])


def _panels(plt, count: int, width: float = 3.6, height: float = 2.55):
    cols = min(3, max(count, 1))
    rows = int(np.ceil(count / cols))
    fig, axes = plt.subplots(rows, cols, figsize=(width * cols + 0.6, height * rows + 0.9), squeeze=False)
    for ax in axes.ravel()[count:]:
        ax.set_visible(False)
    return fig, list(axes.ravel()[:count])


def _spacing(values: np.ndarray, fallback: float = 2.0) -> float:
    steps = np.diff(np.unique(np.round(values, 1)))
    steps = steps[steps > 0.05]
    return float(steps.min()) if len(steps) else fallback


def heatmap(evaluation, split: str, path: Path) -> Path:
    """Mean error per knock point and method. A point where a method has no
    estimate at all is drawn as an empty square with a cross."""
    from matplotlib.colors import LinearSegmentedColormap, Normalize
    from matplotlib.patches import Rectangle

    plt = _pyplot()
    results = evaluation.results
    methods = results["splits"][split]["methods"]
    finite = [p["mean_cm"] for m in methods.values() for p in m["per_point"] if np.isfinite(p["mean_cm"])]
    top = max(float(np.percentile(finite, 98)) if finite else 1.0, 0.5)
    cmap = LinearSegmentedColormap.from_list("error", ERROR_RAMP)
    norm = Normalize(0.0, top, clip=True)
    fig, axes = _panels(plt, len(methods))
    for ax, (name, entry) in zip(axes, methods.items()):
        _plate(ax)
        points = entry["per_point"]
        xs, ys = np.array([p["x_cm"] for p in points]), np.array([p["y_cm"] for p in points])
        side = 0.86 * min(_spacing(xs), _spacing(ys))
        for p in points:
            corner = (p["x_cm"] - side / 2, p["y_cm"] - side / 2)
            if np.isfinite(p["mean_cm"]):
                ax.add_patch(Rectangle(corner, side, side, facecolor=cmap(norm(p["mean_cm"])), edgecolor="none", zorder=2))
            else:
                ax.add_patch(Rectangle(corner, side, side, facecolor="none", edgecolor=capture.MUTED, linewidth=0.8, zorder=2))
                ax.plot(p["x_cm"], p["y_cm"], "x", color=capture.MUTED, markersize=6, zorder=3)
        m = entry["metrics"]
        ax.set_title(f"{name}: median {m['median_cm']:.2f} cm" if np.isfinite(m["median_cm"]) else f"{name}: no estimates")
    fig.tight_layout(rect=(0, 0, 0.9, 0.93))
    bar_ax = fig.add_axes((0.92, 0.2, 0.015, 0.55))
    bar = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=bar_ax)
    bar.set_label(f"mean error per knock point, cm (scale ends at {top:.1f})")
    bar.outline.set_visible(False)
    _title(fig, f"Error over the plate, split: {split}   (+ accelerometer, o piezo disc, x no estimate)", results)
    return capture._finish(plt, fig, path, False)


def _errors(evaluation, split: str, name: str) -> np.ndarray:
    rows = evaluation.tested[split]
    return np.linalg.norm(evaluation.predictions[split][name][rows] - evaluation.xy_cm[rows], axis=1)


def cdf(evaluation, split: str, path: Path) -> Path:
    """Error CDFs: one panel per family of methods, each with the two
    reference lines (floor, Benchmark 1) in grey. A curve ends below 100 %
    by the share of knocks without an estimate."""
    plt = _pyplot()
    results = evaluation.results
    names = list(results["splits"][split]["methods"])
    references = [n for n in names if n in REFERENCE_METHODS]
    families = [(title, [n for n in names if n.startswith(prefixes) and n not in references]) for title, prefixes in FAMILIES]
    placed = {n for _, members in families for n in members}
    other = [n for n in names if n not in placed and n not in references]
    if other:
        families.append(("Other", other))
    families = [(title, members) for title, members in families if members] or [("Reference", [])]
    all_errors = np.concatenate([_errors(evaluation, split, n) for n in names]) if names else np.array([1.0])
    finite = all_errors[np.isfinite(all_errors)]
    x_max = max(float(np.percentile(finite, 99)) if len(finite) else 1.0, 1.0)
    fig, axes = plt.subplots(1, len(families), figsize=(4.2 * len(families) + 0.4, 3.9), sharey=True, squeeze=False)

    def curve(ax, name: str, **style) -> None:
        error = _errors(evaluation, split, name)
        have = np.sort(error[np.isfinite(error)])
        if len(error) == 0:
            return
        share = 100 * np.arange(1, len(have) + 1) / len(error)
        ax.step(np.concatenate([[0.0], have]), np.concatenate([[0.0], share]), where="post", label=name, **style)

    for ax, (title, members) in zip(axes[0], families):
        for name, dash in zip(references, ((4, 2), (1, 1.5))):
            curve(ax, name, color=REFERENCE, linewidth=1.4, dashes=dash)
        for k, name in enumerate(members):
            # More than three members: the palette repeats with another dash.
            curve(ax, name, color=SERIES[k % 3], linewidth=2.0, linestyle=("-", "--", ":")[(k // 3) % 3])
        ax.axvline(2.0, color=capture.AXIS, linewidth=0.8)
        ax.set_xlim(0, x_max)
        ax.set_ylim(0, 100)
        ax.set_title(title)
        ax.set_xlabel("error, cm")
        ax.legend(loc="lower right")
    axes[0][0].set_ylabel("knocks with at most this error, %")
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    _title(fig, f"Error distribution, split: {split}   (grey: floor = perfect zones, b1 = Benchmark 1; vertical line: the 2 cm target)", results)
    return capture._finish(plt, fig, path, False)


def scatter(evaluation, split: str, path: Path) -> Path:
    """Estimates against truth: every estimate as a small dot, and per knock
    point a line from the point (dark dot) to the mean of its estimates."""
    plt = _pyplot()
    results = evaluation.results
    methods = results["splits"][split]["methods"]
    rows = evaluation.tested[split]
    truth = evaluation.xy_cm[rows]
    fig, axes = _panels(plt, len(methods))
    for ax, (name, entry) in zip(axes, methods.items()):
        _plate(ax)
        estimate = evaluation.predictions[split][name][rows]
        ax.plot(estimate[:, 0], estimate[:, 1], ".", color=SERIES[0], markersize=3, alpha=0.35, zorder=2)
        for p in entry["per_point"]:
            if np.isfinite(p["bias_x_cm"]):
                ax.plot([p["x_cm"], p["x_cm"] + p["bias_x_cm"]], [p["y_cm"], p["y_cm"] + p["bias_y_cm"]], color=capture.INK, linewidth=0.9, zorder=3)
        ax.plot(truth[:, 0], truth[:, 1], ".", color=capture.INK, markersize=3.5, zorder=3)
        ax.set_title(name)
    fig.tight_layout(rect=(0, 0, 1, 0.93), h_pad=1.6)
    _title(fig, f"Estimates (blue) and knock points (black; line = mean shift), split: {split}", results)
    return capture._finish(plt, fig, path, False)


def write_all(evaluation, out: Path) -> list[Path]:
    from evaluation import slug

    written = []
    for split, entry in evaluation.results["splits"].items():
        if not entry["methods"]:
            continue
        written.append(heatmap(evaluation, split, out / f"heatmap_{slug(split)}.png"))
        written.append(cdf(evaluation, split, out / f"cdf_{slug(split)}.png"))
        written.append(scatter(evaluation, split, out / f"scatter_{slug(split)}.png"))
    return written
