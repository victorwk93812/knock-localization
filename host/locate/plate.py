"""Plate geometry for Benchmark 2: where the sensors and discs are, which
cell a point is in, and the geometry factor of the arrival-time method.

Nothing is defined twice: the positions come from `live/protocol.py`
(`zone_centre_cm`, `ZONE_CELL`) and `bench/capture.py` (`PIEZO_POS_CM`).
Coordinates are in cm, origin at the plate centre, x along the 30 cm edge.
"""

from __future__ import annotations

import numpy as np

import capture
import protocol

SENSORS = protocol.SENSORS
PIEZOS = protocol.PIEZOS

#: Plate size (x, y) in cm.
PLATE_CM = np.array(protocol.PLATE_CM, dtype=float)
#: Half the plate size: the plate covers [-HALF_CM, +HALF_CM].
HALF_CM = PLATE_CM / 2
#: Size of one of the 3 x 3 cells.
CELL_CM = PLATE_CM / 3

#: Accelerometer positions, row i = I<i> = centre of zone i.
SENSOR_POS_CM = np.array([protocol.zone_centre_cm(z) for z in range(SENSORS)], dtype=float)
#: Piezo disc positions, row k = P<k> (ADC channel k).
PIEZO_POS_CM = np.asarray(capture.PIEZO_POS_CM, dtype=float)

#: The 7 x 5 test grid of proposal section 7.1.
TEST_GRID_X_CM = (-12.0, -8.0, -4.0, 0.0, 4.0, 8.0, 12.0)
TEST_GRID_Y_CM = (-8.0, -4.0, 0.0, 4.0, 8.0)


def test_grid() -> np.ndarray:
    """The 35 test points, (35, 2), row by row from the bottom left."""
    return np.array([(x, y) for y in TEST_GRID_Y_CM for x in TEST_GRID_X_CM], dtype=float)


test_grid.__test__ = False  # the name starts with "test": not a pytest test


def zone_of(xy_cm: np.ndarray) -> np.ndarray:
    """Zone (0..8) of the cell that holds each point; -1 where the point is
    not a finite number. A point outside the plate counts for the nearest
    cell, so an estimate just beyond an edge still has a zone. A point exactly
    on a cell line goes to the cell on its +x / +y side."""
    xy = np.atleast_2d(np.asarray(xy_cm, dtype=float))
    out = np.full(len(xy), -1, dtype=int)
    ok = np.isfinite(xy).all(axis=1)
    col = np.clip(np.floor((xy[ok, 0] + HALF_CM[0]) / CELL_CM[0]), 0, 2).astype(int)
    up = np.clip(np.floor((xy[ok, 1] + HALF_CM[1]) / CELL_CM[1]), 0, 2).astype(int)
    out[ok] = [protocol.CELL_ZONE[(c, 2 - u)] for c, u in zip(col, up)]
    return out


def cell_centre(zone: np.ndarray) -> np.ndarray:
    """Cell centre for each zone; NaN for a zone of -1."""
    zone = np.atleast_1d(np.asarray(zone, dtype=int))
    out = np.full((len(zone), 2), np.nan)
    ok = (zone >= 0) & (zone < SENSORS)
    out[ok] = SENSOR_POS_CM[zone[ok]]
    return out


def geometry_factor(xy_cm: np.ndarray, discs: np.ndarray | None = None) -> np.ndarray:
    """Position error of the arrival-time method per unit of (wave speed x
    timing error), for equal independent timing errors on the discs used:
    sqrt of the x and y diagonal terms of (G^T G)^-1, G = [u_x, u_y, 1] per
    disc (`docs/design/piezo-positions.md`). NaN at a disc or with fewer than
    three discs. A ranking of positions, not a prediction of the error."""
    xy = np.atleast_2d(np.asarray(xy_cm, dtype=float))
    discs = PIEZO_POS_CM if discs is None else np.asarray(discs, dtype=float)
    out = np.full(len(xy), np.nan)
    if len(discs) < 3:
        return out
    for n, r in enumerate(xy):
        delta = r - discs
        d = np.linalg.norm(delta, axis=1)
        if not np.isfinite(d).all() or (d < 1e-9).any():
            continue
        g = np.column_stack([delta / d[:, None], np.ones(len(discs))])
        try:
            cov = np.linalg.inv(g.T @ g)
        except np.linalg.LinAlgError:
            continue
        out[n] = float(np.sqrt(cov[0, 0] + cov[1, 1]))
    return out
