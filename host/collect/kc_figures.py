#!/usr/bin/env python3
"""Figures for the Benchmark 2 guide (docs/app/benchmark2-guide.md), and a
plot of one recorded knock.

Usage (from host/):

    uv run collect/kc_figures.py guide                          # every figure of the guide -> docs/app/img/b2-guide-*
    uv run collect/kc_figures.py guide --only plate,print       # some of them
    uv run collect/kc_figures.py points                         # the table of the knock points (Markdown)
    uv run collect/kc_figures.py knock ../data/collect/<session>             # the last accepted knock -> PNG
    uv run collect/kc_figures.py knock ../data/collect/<session> --row 12    # row 12 of knocks.npz

Nothing here talks to the board, and nothing opens a window.

Where the content comes from, so that a figure cannot differ from the code:

- the knock points: `kc_session.default_points()` (the recorder's own list);
- the plate, the accelerometers and the discs: `kc_checks` (which takes them
  from `host/live/protocol.py` and `host/bench/capture.py`);
- the screenshots: the recorder's window (`knock_collect.App`), drawn
  headless and fed by the simulated firmware (`kc_sim`);
- the evaluation figures: `python -m locate synth` and `python -m locate
  evaluate`, run as the guide tells the reader to run them. SYNTHETIC data.

No figure holds a name, a path or a host name: session directories appear
with their last component only.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence, TextIO

import numpy as np

import kc_paths
import capture

import kc_checks
import kc_protocol as kp
import kc_session as cs
import kc_store as ks

IMG_DIR = kc_paths.HOST_DIR.parent / "docs" / "app" / "img"
PREFIX = "b2-guide-"

#: Diameter of a piezo disc in cm (proposal section 2: 27 mm).
DISC_CM = 2.7
#: Drawn size of an accelerometer module in cm. A symbol, not the outline of
#: the module.
MODULE_CM = 1.2

MM = 1 / 25.4  # inches per millimetre

FIGURES = ("overview", "plate", "print", "window", "knock", "eval")

#: Start of the example session of the screenshots (an arbitrary moment).
EXAMPLE_EPOCH = 1_797_934_500.0
EXAMPLE_DIR = "20261222-101500_main"


def _minus(text: str) -> str:
    return text.replace("-", "\N{MINUS SIGN}")


def _num(value: float) -> str:
    return _minus(f"{value:g}")


# --------------------------------------------------------------------------
# The knock points
# --------------------------------------------------------------------------


def points_markdown(points: Sequence[cs.Point] | None = None) -> str:
    """The table of the guide: every point with its coordinates and its
    distances from two edges of the plate, for marking with a ruler."""
    points = list(points or cs.default_points())
    half_x, half_y = kc_checks.PLATE_CM[0] / 2, kc_checks.PLATE_CM[1] / 2
    lines = [
        "| Point | x [cm] | y [cm] | From the left edge [cm] | From the breadboard edge [cm] | Cell (nearest accelerometer) |",
        "|---|---|---|---|---|---|",
    ]
    for index, p in enumerate(points):
        nearest = int(np.argmin(np.linalg.norm(kc_checks.SENSOR_POS_CM - (p.x_cm, p.y_cm), axis=1)))
        lines.append(f"| {index} | {_num(p.x_cm)} | {_num(p.y_cm)} | {p.x_cm + half_x:g} | {p.y_cm + half_y:g} | I{nearest} |")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# The plate from above
# --------------------------------------------------------------------------


def _draw_plate(ax, points: Sequence[cs.Point], *, cross: bool, font: float, background: str = "white") -> None:
    """The plate in cm on `ax`: outline, cell lines, accelerometers, discs
    and the knock points. `cross`: thin crosses for marking instead of dots."""
    from matplotlib.patches import Circle, Rectangle

    half_x, half_y = kc_checks.PLATE_CM[0] / 2, kc_checks.PLATE_CM[1] / 2
    ax.add_patch(Rectangle((-half_x, -half_y), 2 * half_x, 2 * half_y, fill=False, edgecolor=capture.INK, linewidth=1.3, zorder=3))
    for k in (1, 2):
        x = -half_x + k * kc_checks.CELL_CM[0]
        y = -half_y + k * kc_checks.CELL_CM[1]
        ax.plot([x, x], [-half_y, half_y], color=capture.MUTED, linewidth=0.6, linestyle=(0, (4, 3)), zorder=1)
        ax.plot([-half_x, half_x], [y, y], color=capture.MUTED, linewidth=0.6, linestyle=(0, (4, 3)), zorder=1)
    for k, (x, y) in enumerate(kc_checks.PIEZO_POS_CM):
        ax.add_patch(Circle((x, y), DISC_CM / 2, fill=False, edgecolor=capture.SERIES[1], linewidth=1.0, zorder=2))
        # The label on the side away from the knock point beside the disc.
        ax.text(x, y + (0.75 if y > 0 else -0.75), f"P{k}", color=capture.SERIES[1], fontsize=font, fontweight="bold", ha="center", va="center", zorder=5)
    half = MODULE_CM / 2
    for k, (x, y) in enumerate(kc_checks.SENSOR_POS_CM):
        ax.add_patch(Rectangle((x - half, y - half), MODULE_CM, MODULE_CM, fill=False, edgecolor=capture.INK_2, linewidth=0.9, zorder=2))
        ax.text(x + half + 0.15, y + half + 0.05, f"I{k}", color=capture.INK_2, fontsize=font, fontweight="bold", ha="left", va="bottom", zorder=5)
    for index, p in enumerate(points):
        if cross:
            arm = 0.35
            ax.plot([p.x_cm - arm, p.x_cm + arm], [p.y_cm, p.y_cm], color=capture.SERIES[0], linewidth=0.5, zorder=6)
            ax.plot([p.x_cm, p.x_cm], [p.y_cm - arm, p.y_cm + arm], color=capture.SERIES[0], linewidth=0.5, zorder=6)
        else:
            ax.add_patch(Circle((p.x_cm, p.y_cm), 0.22, facecolor=capture.SERIES[0], edgecolor="none", zorder=6))
        ax.text(p.x_cm - 0.3, p.y_cm + 0.3, str(index), color=capture.SERIES[0], fontsize=font + 1.5, fontweight="bold", ha="right", va="bottom", zorder=7)
        ax.text(
            p.x_cm, p.y_cm - 0.42, f"({_num(p.x_cm)}, {_num(p.y_cm)})", color=capture.INK_2, fontsize=font - 1.5, ha="center", va="top", zorder=7,
            bbox={"boxstyle": "square,pad=0.1", "facecolor": background, "edgecolor": "none"},
        )  # fmt: skip


LEGEND = (
    "blue: knock point with its number and (x, y) in cm        square: accelerometer I0…I8 (symbol, not to size)\n"
    "orange circle: piezo disc P0…P3, 27 mm, under the plate        dashed: the lines of the nine cells"
)


def plate_map(path: Path, points: Sequence[cs.Point] | None = None) -> Path:
    """The plate from above, to scale, as a PNG for the guide."""
    plt = capture._pyplot(False)
    points = list(points or cs.default_points())
    half_x, half_y = kc_checks.PLATE_CM[0] / 2, kc_checks.PLATE_CM[1] / 2
    fig_w, fig_h = 10.6, 8.9
    fig = plt.figure(figsize=(fig_w, fig_h))
    # 1 cm of plate = 0.3 inch on both axes: to scale.
    width, height = (2 * half_x + 2) * 0.3, (2 * half_y + 2) * 0.3
    ax = fig.add_axes(((fig_w - width) / 2 / fig_w, 1.25 / fig_h, width / fig_w, height / fig_h))
    _draw_plate(ax, points, cross=False, font=8.0, background=capture.SURFACE)
    ax.set_xlim(-half_x - 1, half_x + 1)
    ax.set_ylim(-half_y - 1, half_y + 1)
    ax.set_aspect("equal")
    ax.grid(False)
    xs = sorted({p.x_cm for p in points})
    ys = sorted({p.y_cm for p in points})
    ax.set_xticks(xs, [_num(v) for v in xs])
    ax.set_yticks(ys, [_num(v) for v in ys])
    ax.set_xlabel("x [cm], origin at the plate centre")
    ax.set_ylabel("y [cm]")
    top = ax.secondary_xaxis("top", functions=(lambda v: v + half_x, lambda v: v - half_x))
    top.set_xticks([x + half_x for x in xs])
    top.set_xlabel("distance from the left edge [cm]")
    right = ax.secondary_yaxis("right", functions=(lambda v: v + half_y, lambda v: v - half_y))
    right.set_yticks([y + half_y for y in ys])
    right.set_ylabel("distance from the breadboard edge [cm]")
    for axis in (top, right):
        axis.tick_params(colors=capture.MUTED, labelcolor=capture.INK_2)
    ax.text(0, -half_y - 0.2, "▼  breadboard and cables along this edge (y = −10 cm)  ▼", ha="center", va="top", fontsize=9, fontweight="bold", color=capture.INK)
    fig.text(0.02, 0.985, "Knock plate seen from above, to scale: the 35 points of the recorder's default grid", fontsize=11, fontweight="bold", ha="left", va="top")
    fig.text(0.02, 0.012, LEGEND, fontsize=8, color=capture.INK_2, ha="left", va="bottom", linespacing=1.5)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def _print_page(pdf, plt, points, paper_mm: tuple[float, float], x_cm: tuple[float, float], y_cm: tuple[float, float], title: str, bar_x: float, join: bool) -> None:
    """One page at 1:1: one cm of the plate is one cm of paper."""
    fig = plt.figure(figsize=(paper_mm[0] * MM, paper_mm[1] * MM))
    width_mm, height_mm = (x_cm[1] - x_cm[0]) * 10, (y_cm[1] - y_cm[0]) * 10
    left_mm, bottom_mm = (paper_mm[0] - width_mm) / 2, (paper_mm[1] - height_mm) / 2
    ax = fig.add_axes((left_mm / paper_mm[0], bottom_mm / paper_mm[1], width_mm / paper_mm[0], height_mm / paper_mm[1]))
    ax.set_xlim(*x_cm)
    ax.set_ylim(*y_cm)
    ax.axis("off")
    fig.patch.set_facecolor("white")
    _draw_plate(ax, points, cross=True, font=7.0)
    half_y = kc_checks.PLATE_CM[1] / 2
    if join:
        ax.plot([0, 0], [-half_y - 1.2, half_y + 1.2], color=capture.INK, linewidth=0.5, linestyle=(0, (8, 3, 1, 3)), zorder=8)
        first = x_cm[0] < -5  # the sheet with the left half
        ax.text(-0.2 if first else 0.2, half_y + 1.2, "x = 0: join the two sheets on this line", fontsize=7, ha="right" if first else "left", va="center", color=capture.INK)
    # The 100 mm bar: the check of the print scale.
    y_bar = -half_y - 1.1
    ax.plot([bar_x, bar_x + 10], [y_bar, y_bar], color=capture.INK, linewidth=1.0)
    for k in range(11):
        tick = 0.3 if k % 5 == 0 else 0.15
        ax.plot([bar_x + k, bar_x + k], [y_bar, y_bar + tick], color=capture.INK, linewidth=0.6)
    ax.text(bar_x + 5, y_bar - 0.2, "this bar must measure 100 mm: print at 100 % (\"actual size\"), not \"fit to page\"", fontsize=7, ha="center", va="top", color=capture.INK)
    ax.text((x_cm[0] + x_cm[1]) / 2, half_y + 0.35, title, fontsize=8, fontweight="bold", ha="center", va="bottom", color=capture.INK)
    ax.text((x_cm[0] + x_cm[1]) / 2, -half_y - 0.25, "▼  breadboard edge (y = −10 cm)  ▼", fontsize=7, ha="center", va="top", color=capture.INK)
    pdf.savefig(fig, facecolor="white")
    plt.close(fig)


def plate_print(out_dir: Path, points: Sequence[cs.Point] | None = None) -> list[Path]:
    """The plate at 1:1 as PDF: one A3 sheet, and two A4 sheets joined at
    x = 0. The plate outline measures 300 x 200 mm on paper."""
    from matplotlib.backends.backend_pdf import PdfPages

    plt = capture._pyplot(False)
    points = list(points or cs.default_points())
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"Title": "Knock plate, top view, 1:1", "Author": None, "Creator": "kc_figures.py", "Producer": None, "CreationDate": None}
    title = "Knock plate seen from above, 1:1 (outline 300 × 200 mm): knock points, accelerometers I0…I8, discs P0…P3"
    a3 = out_dir / f"{PREFIX}plate-1to1-a3.pdf"
    with PdfPages(a3, metadata=meta) as pdf:
        _print_page(pdf, plt, points, (420.0, 297.0), (-16.0, 16.0), (-12.5, 11.5), title, -5.0, join=False)
    a4 = out_dir / f"{PREFIX}plate-1to1-a4x2.pdf"
    with PdfPages(a4, metadata=meta) as pdf:
        _print_page(pdf, plt, points, (210.0, 297.0), (-16.0, 1.0), (-12.5, 11.5), "Knock plate from above, 1:1, sheet 1 of 2 (left half)", -13.0, join=True)
        _print_page(pdf, plt, points, (210.0, 297.0), (-1.0, 16.0), (-12.5, 11.5), "Knock plate from above, 1:1, sheet 2 of 2 (right half)", 3.0, join=True)
    return [a3, a4]


# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------


def overview(path: Path) -> Path:
    """From the plate to the result table, and the live branch."""
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

    plt = capture._pyplot(False)
    fig = plt.figure(figsize=(11.0, 5.6))
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, 110)
    ax.set_ylim(0, 56)
    ax.axis("off")

    def box(x, y, w, h, title, body, dashed=False, tint=None):
        ax.add_patch(FancyBboxPatch(
            (x, y), w, h, boxstyle="round,pad=0,rounding_size=1.2", linewidth=1.1,
            edgecolor=capture.MUTED if dashed else capture.INK_2, facecolor=tint or "white",
            linestyle=(0, (5, 3)) if dashed else "solid", zorder=2,
        ))  # fmt: skip
        ax.text(x + w / 2, y + h - 1.6, title, ha="center", va="top", fontsize=9.5, fontweight="bold", color=capture.INK, zorder=3)
        ax.text(x + w / 2, y + h - 5.2, body, ha="center", va="top", fontsize=8, color=capture.INK_2, linespacing=1.45, zorder=3)

    def arrow(a, b, label="", dashed=False, dy=1.2, ha="center"):
        ax.add_patch(FancyArrowPatch(
            a, b, arrowstyle="-|>", mutation_scale=13, linewidth=1.3, color=capture.MUTED if dashed else capture.INK_2,
            linestyle=(0, (5, 3)) if dashed else "solid", zorder=1, shrinkA=0, shrinkB=0,
        ))  # fmt: skip
        if label:
            ax.text((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + dy, label, ha=ha, va="bottom", fontsize=7.5, color=capture.INK_2, linespacing=1.35)

    def row(y, text):
        ax.text(1.5, y, text, ha="left", va="center", fontsize=9, fontweight="bold", color=capture.SERIES[0])

    row(53.5, "Record   (sections 2 to 5 of the guide)")
    box(2, 35, 17, 15, "Plate", "9 accelerometers I0…I8\n4 piezo discs P0…P3\n35 marked knock points")
    box(27, 35, 21, 15, "Board: knock_collect", "firmware; per knock the raw\nwindows of all 9 + 4 inputs,\nnothing computed on the board")
    box(58, 35, 21, 15, "Laptop: knock_collect.py", "the recorder: shows the point,\nsays when to knock, labels\nand checks every knock")
    box(87, 35, 21, 15, "Session directory", "data/collect/<stamp>_<set>/\nraw.log    labels.jsonl\nsession.json    knocks.npz")
    arrow((19, 42.5), (27, 42.5), "wires")
    arrow((48, 42.5), (58, 42.5), "USB serial\n921 600 baud\nK, I, P, E lines")
    arrow((79, 42.5), (87, 42.5), "one per\nsession")

    row(30.5, "Check and analyse   (sections 6 and 7)")
    box(87, 13, 21, 15, "After each session", "knock_collect.py summary\npython -m locate features\nkc_figures.py knock")
    box(51, 13, 26, 15, "python -m locate evaluate", "all sessions together: features,\nmethods 2a to 2d, splits\n(random, leave-points-out, …)")
    box(14, 13, 27, 15, "Tables and figures", "results.md    results.json\npredictions.npz\nheat map, CDF, scatter (PNG)")
    arrow((97.5, 35), (97.5, 28))
    arrow((87, 20.5), (77, 20.5))
    arrow((51, 20.5), (41, 20.5))

    row(9.2, "Live   (in preparation: docs/app/benchmark2-live.md)")
    box(51, 1, 57, 6.4, "", "", dashed=True)
    ax.text(79.5, 4.2, "locate train  →  a model file  →  locate live: the estimated point on the plate map", ha="center", va="center", fontsize=8.5, color=capture.INK_2)
    arrow((97.5, 13), (97.5, 7.4), dashed=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------
# The recorder's window, from the simulator
# --------------------------------------------------------------------------


class _Clock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class SimBench:
    """A session on the default grid, the simulated firmware and a clock that
    this code moves: the recorder as it runs with `--sim`, without waiting."""

    def __init__(self, directory: Path, seed: int = 5, person: str = "A") -> None:
        import kc_sim
        import knock_collect

        self.clock = _Clock()
        points = cs.default_points()
        plan = cs.make_plan(len(points), cs.DEFAULT_PER_POINT, cs.PASSES, cs.DEFAULT_PASSES, seed)
        meta = cs.session_meta(
            points, plan, set_name="main", person=person, tool="fingertip", force="medium", note="", order=cs.PASSES,
            passes=cs.DEFAULT_PASSES, per_point=cs.DEFAULT_PER_POINT, seed=seed, source="simulation", started=EXAMPLE_EPOCH,
        )  # fmt: skip
        self.session = cs.Collector(directory, meta, points, plan, now=self.clock.now, epoch=lambda t: EXAMPLE_EPOCH + t - 100.0)
        self.sim = kc_sim.CollectSim(kp.DEFAULT_SETTINGS, seed=1)
        self.driver = knock_collect.Driver(self.session, self.clock, self.sim, seed=1, source="simulation")

    def step(self, dt: float = 0.05) -> None:
        self.clock.now += dt
        self.driver.tick(self.clock.now)
        self.session.take_notices()

    def wait_for(self, phase: str, limit: int = 2000) -> None:
        for _ in range(limit):
            if self.session.done or self.driver.phase == phase:
                return
            self.step()
        raise RuntimeError(f"phase {phase!r} not reached")

    def knock(self, pos_cm: tuple[float, float] | None = None) -> None:
        self.wait_for(cs.KNOCK)
        if not self.session.done:
            self.driver.sim_knock(self.clock.now, pos_cm)
            self.step()

    def knock_until(self, accepted: int) -> None:
        while not self.session.done and self.session.counts()["accepted"] < accepted:
            self.knock()


def window_shots(out_dir: Path, knocks_before: int = 232, work_dir: Path | None = None) -> tuple[list[Path], Path]:
    """Two frames of the recorder's window, drawn headless from a simulated
    session: green (the next knock counts), and amber right after a knock on
    the wrong mark (the label warning). Returns the PNGs and the session
    directory, which then holds `knocks_before` + 1 knocks."""
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    import knock_collect

    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(work_dir or tempfile.mkdtemp(prefix="kc_figures_"))
    directory = work_dir / EXAMPLE_DIR
    bench = SimBench(directory)
    bench.knock_until(knocks_before)
    bench.wait_for(cs.KNOCK)
    app = knock_collect.App(bench.driver, knock_collect.DEFAULT_SIZE, sound=False)
    paths = []
    try:
        app.step()
        paths.append(app.screenshot(out_dir / f"{PREFIX}window-knock.png"))
        # A knock on the wrong mark: the corner of the plate furthest from the target.
        target = bench.session.target
        wrong = (-12.0 if target.x_cm >= 0 else 12.0, -8.0 if target.y_cm >= 0 else 8.0)
        bench.driver.sim_knock(bench.clock.now, wrong)
        bench.step()
        app.step()
        paths.append(app.screenshot(out_dir / f"{PREFIX}window-label.png"))
    finally:
        app.close()
        bench.session.close(bench.clock.now)
    return paths, directory


# --------------------------------------------------------------------------
# One knock of a session
# --------------------------------------------------------------------------

#: Where each accelerometer's panel goes: as the sensors lie on the plate.
_PANEL = {5: (0, 0), 4: (0, 1), 3: (0, 2), 6: (1, 0), 8: (1, 1), 2: (1, 2), 7: (2, 0), 0: (2, 1), 1: (2, 2)}


def knock_figure(session_dir: Path | str, row: int | None = None, path: Path | None = None, note: str = "") -> Path:
    """One knock of `knocks.npz` as a PNG: the four piezo channels with the
    onsets the recorder's rule finds, and the nine accelerometers' dynamic
    acceleration, laid out as on the plate. `row` is the row in `knocks.npz`
    (from 0); default: the last accepted knock."""
    session_dir = Path(session_dir)
    with np.load(session_dir / ks.NPZ) as data:
        accepted = data["accepted"].astype(bool)
        if len(accepted) == 0:
            raise ValueError(f"{session_dir / ks.NPZ}: no knocks")
        if row is None:
            rows = np.flatnonzero(accepted)
            row = int(rows[-1]) if len(rows) else len(accepted) - 1
        if not 0 <= row < len(accepted):
            raise ValueError(f"row {row}: {ks.NPZ} has rows 0 to {len(accepted) - 1}")
        piezo = data["piezo"][row].astype(float)
        imu = data["imu_mg"][row].astype(float)
        imu_t = data["imu_t_us"][row].astype(float)
        xy = data["xy_cm"][row].astype(float)
        point, knock_n, src, flags = int(data["point_id"][row]), int(data["knock_n"][row]), str(data["src"][row]), str(data["flags"][row])
        imu_pre, piezo_pre = int(data["imu_pre"]), int(data["piezo_pre"])
        imu_hz, piezo_hz = float(data["imu_hz"]), float(data["piezo_hz"])
    check = kc_checks.check_knock(imu, piezo, imu_pre, piezo_pre, (float(xy[0]), float(xy[1])))

    plt = capture._pyplot(False)
    fig = plt.figure(figsize=(12.5, 7.2), layout="constrained")
    left, right = fig.subfigures(1, 2, width_ratios=(1.0, 1.15))
    state = "accepted" if accepted[row] else "NOT accepted"
    fig.suptitle(
        f"{session_dir.name}, row {row}: knock {knock_n} ({src}), point {point} at ({_num(xy[0])}, {_num(xy[1])}) cm, "
        f"flags {flags or '-'}, {state}" + (f"\n{note}" if note else ""),
        x=0.01, ha="left", fontsize=10, fontweight="bold",
    )  # fmt: skip

    t_ms = (np.arange(piezo.shape[0]) - piezo_pre) / piezo_hz * 1000.0
    axes = left.subplots(4, 1, sharex=True)
    for ch, ax in enumerate(axes):
        ax.plot(t_ms, piezo[:, ch], color=capture.SERIES[ch], linewidth=0.8)
        title = f"P{ch}   peak {np.abs(piezo[:, ch] - np.median(piezo[: max(1, piezo_pre // 2), ch])).max():.0f} counts"
        onset = check.onsets[ch]
        if np.isfinite(onset):
            ax.axvline(onset / piezo_hz * 1000.0, color=capture.INK_2, linewidth=0.9, linestyle="--")
            title += f"   onset {_minus(f'{onset / piezo_hz * 1e6:.0f}')} µs"
        else:
            title += "   NO ONSET"
        if ch in check.clipped:
            title += "   CLIPPED"
        ax.set_title(title, fontsize=9, loc="left")
        ax.set_ylabel("counts")
    axes[-1].set_xlabel("time relative to the trigger [ms]   (dashed: onset)")

    grid = right.subplots(3, 3, sharex=True, sharey=True)
    base = np.nanmean(imu[:, :imu_pre], axis=1, keepdims=True) if imu_pre else np.zeros((imu.shape[0], 1, 3))
    dynamic = np.linalg.norm(imu - base, axis=2)  # (9, S) mg
    nominal_ms = (np.arange(imu.shape[1]) - imu_pre) / imu_hz * 1000.0
    for k, (r, c) in _PANEL.items():
        ax = grid[r][c]
        strongest = check.strongest == k
        if k in check.missing:
            ax.text(0.5, 0.5, "no data", transform=ax.transAxes, ha="center", va="center", color=capture.MUTED)
            ax.set_title(f"I{k}", fontsize=9, loc="left")
            continue
        t = np.where(np.isfinite(imu_t[k]), imu_t[k] / 1000.0, nominal_ms)
        ax.plot(t, dynamic[k], color=capture.SERIES[1] if strongest else capture.SERIES[0], linewidth=1.2, marker="o", markersize=2.5)
        ax.axvline(0.0, color=capture.AXIS, linewidth=0.8)
        ax.set_title(f"I{k}   peak {check.peaks_mg[k]:.0f} mg", fontsize=9, loc="left")
    for ax in grid[-1]:
        ax.set_xlabel("ms after the trigger")
    for line in grid:
        line[0].set_ylabel("|a − baseline| [mg]")
    right.suptitle("Accelerometers, placed as on the plate (breadboard edge at the bottom); orange: the largest peak", fontsize=9, color=capture.INK_2)
    left.suptitle("Piezo discs (ADC counts)", fontsize=9, color=capture.INK_2)
    path = Path(path) if path else session_dir / f"knock-row{row}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=100)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------
# Evaluation figures from SYNTHETIC data
# --------------------------------------------------------------------------

EVAL_SPLIT = "leave-points-out"


def eval_figures(out_dir: Path, preset: str = "full", methods: str | None = None, work_dir: Path | None = None) -> list[Path]:
    """`locate synth` and `locate evaluate`, as the guide runs them, and the
    three figures of the leave-points-out split. The figures carry
    "SYNTHETIC DATA" in their title: they show what the outputs look like,
    not how well a method works."""
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(work_dir or tempfile.mkdtemp(prefix="kc_figures_"))
    sessions, run = work_dir / "collect-synthetic", work_dir / "locate"
    env = dict(os.environ, MPLBACKEND="Agg")

    def locate(*args: str) -> None:
        done = subprocess.run([sys.executable, "-m", "locate", *args], cwd=kc_paths.HOST_DIR, env=env, capture_output=True, text=True)
        if done.returncode != 0:
            raise RuntimeError(f"locate {args[0]} failed:\n{done.stderr[-2000:]}")

    locate("synth", "--out", str(sessions), "--preset", preset)
    locate("evaluate", str(sessions), "--out", str(run), *(("--methods", methods) if methods else ()))
    written = []
    for kind in ("heatmap", "cdf", "scatter"):
        target = out_dir / f"{PREFIX}eval-{kind}.png"
        shutil.copyfile(run / f"{kind}_{EVAL_SPLIT}.png", target)
        written.append(target)
    return written


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def make_guide_figures(out_dir: Path, only: Sequence[str] = FIGURES, window_knocks: int = 232, eval_preset: str = "full", eval_methods: str | None = None) -> list[Path]:
    unknown = [name for name in only if name not in FIGURES]
    if unknown:
        raise ValueError(f"unknown figure(s) {', '.join(unknown)}; known: {', '.join(FIGURES)}")
    written: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="kc_figures_") as tmp:
        work = Path(tmp)
        if "overview" in only:
            written.append(overview(out_dir / f"{PREFIX}overview.png"))
        if "plate" in only:
            written.append(plate_map(out_dir / f"{PREFIX}plate.png"))
        if "print" in only:
            written += plate_print(out_dir)
        if "window" in only or "knock" in only:
            shots_dir = out_dir if "window" in only else work / "shots"
            shots, session_dir = window_shots(shots_dir, window_knocks, work / "session")
            if "window" in only:
                written += shots
            if "knock" in only:
                written.append(knock_figure(session_dir, 0, out_dir / f"{PREFIX}knock.png", note="SIMULATED knock (kc_sim): it shows the layout of the plot, not the plate"))
        if "eval" in only:
            written += eval_figures(out_dir, eval_preset, eval_methods, work / "eval")
    return written


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Figures of the Benchmark 2 guide, and a plot of one recorded knock.")
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("guide", help="write the guide's figures")
    g.add_argument("--out", type=Path, default=IMG_DIR, help="where the files go (default: docs/app/img)")
    g.add_argument("--only", help=f"comma-separated subset of {','.join(FIGURES)} (default: all)")
    g.add_argument("--window-knocks", type=int, default=232, metavar="N", help="knocks of the simulated session before the screenshots (default 232)")
    g.add_argument("--eval-preset", choices=("full", "small"), default="full", help="preset of `locate synth` (default full)")
    g.add_argument("--eval-methods", help="methods for `locate evaluate` (default: all)")
    sub.add_parser("points", help="print the table of the default knock points (Markdown)")
    k = sub.add_parser("knock", help="one knock of a session as a PNG")
    k.add_argument("session", type=Path, help="session directory")
    k.add_argument("--row", type=int, help="row in knocks.npz, from 0 (default: the last accepted knock)")
    k.add_argument("--out", type=Path, metavar="PNG", help="output file (default: knock-row<N>.png in the session directory)")
    return p


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = out if out is not None else sys.stdout
    try:
        if args.command == "points":
            print(points_markdown(), file=out)
        elif args.command == "knock":
            print(f"wrote {knock_figure(args.session, args.row, args.out)}", file=out)
        else:
            only = tuple(args.only.split(",")) if args.only else FIGURES
            for path in make_guide_figures(args.out, only, args.window_knocks, args.eval_preset, args.eval_methods):
                print(f"wrote {path.name}  ({path.stat().st_size / 1000:.0f} kB)", file=out)
    except (ValueError, OSError, RuntimeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
