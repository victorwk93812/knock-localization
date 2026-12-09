#!/usr/bin/env python3
"""Computed (not measured) curves and numbers used in the report.

Writes to report/figures/plotdata/:

  frontend.csv   magnitude of the piezo front end's transfer function, from
                 the disc's open-circuit voltage to the ADC pin, for the old
                 and the new bias resistor and for a 10 nF and a 30 nF disc
  floor.csv      distance from a knock to the centre of its 10 x 6.67 cm cell:
                 mean (closed form and numerical), RMS, median, 90th percentile
                 for a uniform knock position, and the same for the 7 x 5 test
                 grid of the evaluation protocol
  tdoa_dop.csv   dilution of precision of the arrival-time method (2c) on a
                 0.5 cm grid over the plate

and prints every number the text quotes, so the calculations in sections 4, 6,
9 and 10 can be checked in one run. Standard library only.

    python3 report/scripts/model_curves.py
"""

from __future__ import annotations

import cmath
import csv
import math
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "figures" / "plotdata"


# ---------------------------------------------------------------------------
# Piezo front end
# ---------------------------------------------------------------------------
R_S = 10e3      # series resistor
C_F = 1e-9      # filter capacitor at the pin
F_S = 100e3     # conversions per second per channel
C_ADC = 5.7e-12 # fitted, see section 4.2
R_ADC = 1 / (F_S * C_ADC)


def h_frontend(f: float, r_b: float, c_p: float) -> complex:
    """V(ADC pin) / V(open-circuit disc). The disc is a source in series with c_p."""
    s = 2j * math.pi * f
    z_cf = 1 / (s * C_F)
    z_pin = z_cf * R_ADC / (z_cf + R_ADC)          # 1 nF parallel to the ADC's average load
    z_branch = R_S + z_pin
    z_load = r_b * z_branch / (r_b + z_branch)     # at node P
    z_src = 1 / (s * c_p)
    return (z_load / (z_load + z_src)) * (z_pin / z_branch)


def corner_low(r_b: float, c_p: float) -> float:
    return 1 / (2 * math.pi * r_b * c_p)


def frontend() -> None:
    cases = [
        ("new_10n", 100e3, 10e-9),
        ("new_30n", 100e3, 30e-9),
        ("old_10n", 1e6, 10e-9),
        ("old_30n", 1e6, 30e-9),
    ]
    freqs = [10 ** (k / 40) for k in range(0, 5 * 40 + 1)]  # 1 Hz .. 100 kHz
    with open(OUT / "frontend.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["f_hz", *[name + "_db" for name, _, _ in cases]])
        for fr in freqs:
            w.writerow([f"{fr:.4g}", *[f"{20 * math.log10(abs(h_frontend(fr, r, c))):.3f}" for _, r, c in cases]])
    print("front end")
    for r_b in (100e3, 1e6):
        for c_p in (10e-9, 30e-9):
            print(f"  high-pass corner, R_b = {r_b / 1e3:.0f} k, C_p = {c_p * 1e9:.0f} nF: {corner_low(r_b, c_p):.1f} Hz")
    print(f"  low-pass corner, 10 k / 1 nF: {1 / (2 * math.pi * R_S * C_F):.0f} Hz")
    print(f"  low-pass corner, 22 k / 470 pF: {1 / (2 * math.pi * 22e3 * 470e-12):.0f} Hz")
    for v in (40.0,):
        print(f"  clamp current for a +{v:.0f} V spike: {(v - 3.95) / R_S * 1e3:.2f} mA; "
              f"-{v:.0f} V: {(v - 0.65) / R_S * 1e3:.2f} mA; with 22 k: {(v - 3.95) / 22e3 * 1e3:.2f} mA")
    print(f"  divider current: {3.3 / 20e3 * 1e6:.0f} uA (10 k + 10 k), {3.3 / 200e3 * 1e6:.1f} uA (100 k + 100 k)")

    # Idle level while the ADC scans: V = V0 * R_adc / (R_adc + R_s + R_b + N * R_th)
    def idle(r_b: float, r_th: float, r_adc: float, n: int = 4, v0: float = 1.65) -> float:
        return v0 * r_adc / (r_adc + R_S + r_b + n * r_th)

    print(f"  R_adc = 1 / (f C) = {R_ADC / 1e6:.3f} M ohm for {C_ADC * 1e12:.1f} pF")
    print(f"  old network, bias resistor only: {1.65 * R_ADC / (R_ADC + 1e6):.3f} V")
    print(f"  old network, full model: {idle(1e6, 50e3, R_ADC):.3f} V")
    v_new = idle(100e3, 5e3, R_ADC)
    print(f"  new network, full model: {v_new:.3f} V = {v_new / 3.3 * 4096:.0f} counts")
    v_old_meas = (1048 + 1050 + 1010 + 1032) / 4 / 1000
    v_new_meas = (1908.2 + 1908.5 + 1894.3 + 1893.3) / 4 * 3.3 / 4096
    r_old = 1.21e6 * v_old_meas / (1.65 - v_old_meas)
    r_new = 0.13e6 * v_new_meas / (1.65 - v_new_meas)
    print(f"  measured means: old {v_old_meas:.3f} V, new {v_new_meas:.3f} V")
    print(f"  R_adc fitted to the old network (full model): {r_old / 1e6:.2f} M ohm -> {1e12 / (F_S * r_old):.1f} pF")
    print(f"  R_adc fitted to the new network (full model): {r_new / 1e6:.2f} M ohm -> {1e12 / (F_S * r_new):.1f} pF")

    # Impedance of node P at 60 Hz (current injected into the node)
    w = 2 * math.pi * 60
    for c_p in (10e-9, 15e-9, 30e-9):
        z_old = abs(1 / (1 / 1e6 + 1j * w * c_p))
        z_new = abs(1 / (1 / 1e5 + 1j * w * c_p))
        print(f"  |Z_P| at 60 Hz, C_p = {c_p * 1e9:.0f} nF: old {z_old / 1e3:.0f} k, new {z_new / 1e3:.0f} k, ratio {z_old / z_new:.2f}")


# ---------------------------------------------------------------------------
# Quantization floor of the 3 x 3 classifier
# ---------------------------------------------------------------------------
CELL_X, CELL_Y = 10.0, 20.0 / 3.0


def mean_distance_to_centre(a: float, b: float) -> float:
    """Mean of sqrt(x^2 + y^2) over a rectangle a x b centred on the origin."""
    p, q = a / 2, b / 2
    r = math.hypot(p, q)
    return r / 3 + p * p / (6 * q) * math.log((q + r) / p) + q * q / (6 * p) * math.log((p + r) / q)


def floor() -> None:
    closed = mean_distance_to_centre(CELL_X, CELL_Y)
    # Midpoint rule on a fine grid: independent of the closed form.
    n = 1500
    ds = []
    for i in range(n):
        x = (i + 0.5) / n * CELL_X / 2
        for j in range(n):
            y = (j + 0.5) / n * CELL_Y / 2
            ds.append(math.hypot(x, y))
    ds.sort()
    numeric = sum(ds) / len(ds)
    median = ds[len(ds) // 2]
    p90 = ds[int(0.9 * len(ds))]
    rms = math.sqrt((CELL_X**2 + CELL_Y**2) / 12)

    centres = [(cx, cy) for cx in (-10.0, 0.0, 10.0) for cy in (-CELL_Y, 0.0, CELL_Y)]
    grid = sorted(
        min(math.hypot(x - cx, y - cy) for cx, cy in centres)
        for x in range(-12, 13, 4)
        for y in range(-8, 9, 4)
    )
    grid_mean = sum(grid) / len(grid)

    rows = [
        ["uniform_mean_closed_form", f"{closed:.4f}"],
        ["uniform_mean_numerical", f"{numeric:.4f}"],
        ["uniform_rms", f"{rms:.4f}"],
        ["uniform_median", f"{median:.4f}"],
        ["uniform_p90", f"{p90:.4f}"],
        ["uniform_max", f"{math.hypot(CELL_X / 2, CELL_Y / 2):.4f}"],
        ["grid_points", len(grid)],
        ["grid_mean", f"{grid_mean:.4f}"],
        ["grid_median", f"{grid[len(grid) // 2]:.4f}"],
        ["grid_max", f"{grid[-1]:.4f}"],
        ["square_15cm_mean", f"{mean_distance_to_centre(15, 15):.4f}"],
    ]
    with open(OUT / "floor.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["quantity", "cm"])
        w.writerows(rows)
    print("quantization floor (cm)")
    for name, value in rows:
        print(f"  {name}: {value}")


# ---------------------------------------------------------------------------
# Plate
# ---------------------------------------------------------------------------
def plate() -> None:
    e, rho, h, nu = 3.2e9, 1190.0, 2e-3, 0.35
    d = e * h**3 / (12 * (1 - nu**2))
    m = rho * h
    a, b = 0.30, 0.20
    print("plate")
    print(f"  D = {d:.3f} N m, rho h = {m:.2f} kg/m^2, (D / rho h)^(1/4) = {(d / m) ** 0.25:.4f}")
    print(f"  mass = {a * b * m * 1e3:.0f} g; stiffness ratio 5 mm / 2 mm = {(5 / 2) ** 3:.1f}")
    for f in (100, 162, 200, 1000, 2000, 5000, 8000):
        c = math.sqrt(2 * math.pi * f) * (d / m) ** 0.25
        print(f"  f = {f:5d} Hz: c_p = {c:6.1f} m/s, c_g = {2 * c:6.1f} m/s, lambda = {100 * c / f:5.2f} cm")
    for f in (162, 200):
        print(f"  modes below {f} Hz (asymptotic): {a * b * f / 2 * math.sqrt(m / d):.1f}")
    for mm, nn in ((1, 1), (2, 1), (1, 2), (3, 1), (2, 2)):
        fmn = math.pi / 2 * math.sqrt(d / m) * ((mm / a) ** 2 + (nn / b) ** 2)
        print(f"  simply supported mode ({mm},{nn}): {fmn:.0f} Hz")
    for eta in (0.02, 0.06):
        for f in (100, 1000, 5000):
            k = 2 * math.pi * f / (math.sqrt(2 * math.pi * f) * (d / m) ** 0.25)
            print(f"  eta = {eta}: f = {f} Hz: alpha = {eta * k / 4:.2f} /m, T60 = {2.2 / (eta * f) * 1e3:.0f} ms")


# ---------------------------------------------------------------------------
# Sensor bus
# ---------------------------------------------------------------------------
def bus() -> None:
    bit = 1 / 400e3
    overhead = 8 * (2 + 5 + 3) + (5 + 3)       # bytes per round that are not FIFO data
    data = 9 * 8 * 6                           # nine sensors, 8 frames of 6 bytes per 20 ms
    total = overhead + data
    print("sensor bus")
    print(f"  data: {9 * 400 * 6} bytes/s; bus capacity {1 / (9 * bit):.0f} bytes/s")
    print(f"  bytes per 20 ms round: {overhead} + {data} = {total}; nominal {total * 9 * bit * 1e3:.2f} ms "
          f"= {total * 9 * bit / 20e-3 * 100:.1f} % of the period")
    print(f"  measured average round 14.361 ms -> {14361 / (total * 9):.2f} us per bit, "
          f"{14.361 / 20 * 100:.0f} % of the period")
    print(f"  at 800 Hz: {(overhead + 2 * data) * 9 * bit / 20e-3 * 100:.0f} % of the period (nominal)")
    print(f"  longest transfer (1020 + 3 bytes): {1023 * 9 * bit * 1e3:.1f} ms at 400 kHz, "
          f"{1023 * 9 / 100e3 * 1e3:.1f} ms at 100 kHz")
    print(f"  latency of Benchmark 1: best {37.5 + 13.2:.1f}, typical {37.5 + 1.25 + 10 + 14.4:.1f}, "
          f"worst {37.5 + 2.5 + 20 + 19.4:.1f} ms")


# ---------------------------------------------------------------------------
# Arrival-time method (2c): geometric dilution of precision
# ---------------------------------------------------------------------------
PIEZOS = [(-5.0, 10 / 3), (5.0, 10 / 3), (5.0, -10 / 3), (-5.0, -10 / 3)]   # cm


def _inv3(m: list[list[float]]) -> list[list[float]]:
    (a, b, c), (d, e, f), (g, h, i) = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    return [
        [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
        [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
        [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det],
    ]


def hdop(x: float, y: float, discs: list[tuple[float, float]] | None = None) -> float:
    """Position RMS error divided by (speed x RMS onset-time error), for the
    least-squares solution of t_j = t0 + |r - p_j| / v in (x, y, t0) with
    independent, equal onset errors on the four discs: sqrt(C_xx + C_yy)
    with C = (G^T G)^-1 and rows G_j = [u_jx, u_jy, 1], u_j the unit vector
    from disc j to the knock."""
    rows = []
    for px, py in (discs or PIEZOS):
        d = math.hypot(x - px, y - py)
        if d < 1e-9:
            return float("nan")
        rows.append(((x - px) / d, (y - py) / d, 1.0))
    gtg = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    c = _inv3(gtg)
    return math.sqrt(c[0][0] + c[1][1])


def tdoa() -> None:
    with (OUT / "tdoa_dop.csv").open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["x_cm", "y_cm", "dop", "log10_dop"])
        for iy in range(41):
            y = -10 + 0.5 * iy
            for ix in range(61):
                x = -15 + 0.5 * ix
                # The discs (y = +-3.33 cm) are not on this 0.5 cm grid, so
                # no node is singular. Values are capped at 40 for the plot.
                d = min(hdop(x, y), 40.0)
                w.writerow([f"{x:.1f}", f"{y:.1f}", f"{d:.3f}", f"{math.log10(d):.4f}"])
            fh.write("\n")
    print("arrival-time method: dilution of precision (position RMS / (v sigma_t))")
    for pt in [(0, 0), (4, 0), (0, 4), (8, 0), (8, 4), (12, 0), (0, 8), (12, 8)]:
        print(f"  {pt}: {hdop(*pt):.2f}")
    grid = [(x, y) for x in (-12, -8, -4, 0, 4, 8, 12) for y in (-8, -4, 0, 4, 8)]
    vals = sorted(hdop(x, y) for x, y in grid)
    print(f"  7 x 5 test grid: min {vals[0]:.2f}, median {vals[len(vals) // 2]:.2f}, max {vals[-1]:.2f}; "
          f"points with DOP <= 2: {sum(v <= 2 for v in vals)} of {len(vals)}")
    # For comparison only: the same discs further out (not the built layout).
    for ax, ay in ((7.5, 5.0), (12.0, 8.0), (13.0, 8.5)):
        alt = [(-ax, ay), (ax, ay), (ax, -ay), (-ax, -ay)]
        v2 = sorted(hdop(x + 0.01, y + 0.01, alt) for x, y in grid)
        print(f"  discs at (+-{ax}, +-{ay}): test grid min {v2[0]:.2f}, median {v2[len(v2) // 2]:.2f}, "
              f"max {v2[-1]:.2f}; points with DOP <= 2: {sum(v <= 2 for v in v2)} of {len(v2)}")
    for v in (225.4, 450.8):
        print(f"  v = {v} m/s: one sample (10 us) = {v * 10e-6 * 1e3:.2f} mm of path; "
              f"2 cm of path = {0.02 / v * 1e6:.0f} us")
    # Largest arrival-time differences between two discs
    for name, d in (("x spacing", 0.10), ("y spacing", 0.0667), ("diagonal", math.hypot(0.10, 0.0667))):
        print(f"  {name} {d * 100:.2f} cm: {d / 450.8 * 1e3:.2f} to {d / 225.4 * 1e3:.2f} ms")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    frontend()
    floor()
    plate()
    bus()
    tdoa()
