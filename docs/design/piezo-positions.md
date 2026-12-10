# Where the piezo discs sit, and the calculation behind it

The four piezo discs are at **(±13, ±5) cm**: P0 (+13, −5), P1 (+13, +5),
P2 (−13, +5), P3 (−13, −5). They were first planned at the four inner grid
intersections, (±5, ±3.33) cm, and were moved on 10 December 2026, before
anything was glued. This page records the calculation that led to the move.

The disc numbers were reassigned on the same day (proposal §2): P0 and P2
changed places, so that the leads reach A0–A3 in order without crossing. The
four positions are the same, so every factor on this page is unchanged; only
the table of direction vectors below is listed by disc name, and it uses the
new names (for the planned positions too: P*k* is the disc in the same
quadrant).

Everything here is **computed from geometry, not measured**. The same material is
in the report (§10, method 2c, and appendix F).

## The question

Method 2c of Benchmark 2 locates a knock from the times at which its wave reaches
the four discs. Each measured time has some error. The calculation answers: for a
given timing error, how large is the position error, and how does that depend on
where the discs are?

## The model

A wave that leaves the knock position $\mathbf r = (x, y)$ at time $t_0$ and
travels at speed $v$ reaches disc $j$ at position $\mathbf p_j$ at

$$t_j = t_0 + \frac{\lVert \mathbf r - \mathbf p_j \rVert}{v}, \qquad j = 0, \dots, 3$$

There are three unknowns ($x$, $y$, $t_0$) and four measured times. They are
solved by least squares.

## From timing error to position error

Move the knock by a small $(\delta x, \delta y)$ and shift its time by
$\delta t_0$. The path to disc $j$ changes by
$\mathbf u_j \cdot (\delta x, \delta y)$, where $\mathbf u_j$ is the unit vector
from the disc to the knock, and every arrival time shifts by $\delta t_0$. In
units of length ($v\,\delta t$) this is one row per disc:

$$v\,\delta t_j = u_{jx}\,\delta x + u_{jy}\,\delta y + v\,\delta t_0,
\qquad
G = \begin{bmatrix} u_{0x} & u_{0y} & 1 \\ u_{1x} & u_{1y} & 1 \\ u_{2x} & u_{2y} & 1 \\ u_{3x} & u_{3y} & 1 \end{bmatrix}$$

If the four timing errors are independent and have the same standard deviation
$\sigma_t$, the least-squares solution has the covariance
$(v\,\sigma_t)^2\,(G^\mathsf{T} G)^{-1}$. The position error is therefore

$$\sigma_r = \sqrt{\sigma_x^2 + \sigma_y^2} = F \cdot v\,\sigma_t,
\qquad
F = \sqrt{\bigl[(G^\mathsf{T} G)^{-1}\bigr]_{xx} + \bigl[(G^\mathsf{T} G)^{-1}\bigr]_{yy}}$$

The factor $F$ depends only on where the knock is relative to the discs. Satellite
navigation calls the same quantity dilution of precision (the report writes DOP).

## Why the direction of the discs matters

$F$ is small when the discs are seen from the knock in well-spread directions. It
is large when they all lie on one side: the $x$ and $y$ columns of $G$ then
resemble the constant column, so a change of position can hardly be told apart
from a change of $t_0$. The arrival times then give the direction of the knock
well and its distance poorly.

The rows $(u_{jx}, u_{jy})$ for a knock at the test point (12, 8):

| Disc | Planned, (±5, ±3.33) | Built, (±13, ±5) |
|---|---|---|
| P0 | (0.53, 0.85) | (−0.08, 1.00) |
| P1 | (0.83, 0.55) | (−0.32, 0.95) |
| P2 | (0.96, 0.26) | (0.99, 0.12) |
| P3 | (0.83, 0.55) | (0.89, 0.46) |
| $F$ | 14.9 | 4.9 |

With the planned positions all four vectors point up and to the right. With the
built positions they cover about a quarter turn, which is why the corner points
remain the worst.

## The factor at the 35 test points

Columns are x in cm, rows are y in cm.

Planned positions, (±5, ±3.33) cm:

| y \ x | −12 | −8 | −4 | 0 | +4 | +8 | +12 |
|---|---|---|---|---|---|---|---|
| +8 | 14.9 | 9.7 | 7.0 | 4.4 | 7.0 | 9.7 | 14.9 |
| +4 | 16.8 | 8.2 | 1.9 | 1.6 | 1.9 | 8.2 | 16.8 |
| 0 | 12.8 | 3.5 | 1.1 | 1.1 | 1.1 | 3.5 | 12.8 |
| −4 | 16.8 | 8.2 | 1.9 | 1.6 | 1.9 | 8.2 | 16.8 |
| −8 | 14.9 | 9.7 | 7.0 | 4.4 | 7.0 | 9.7 | 14.9 |

Built positions, (±13, ±5) cm:

| y \ x | −12 | −8 | −4 | 0 | +4 | +8 | +12 |
|---|---|---|---|---|---|---|---|
| +8 | 4.9 | 2.3 | 2.2 | 2.2 | 2.2 | 2.3 | 4.9 |
| +4 | 1.1 | 1.3 | 1.5 | 1.6 | 1.5 | 1.3 | 1.1 |
| 0 | 1.1 | 1.1 | 1.4 | 1.5 | 1.4 | 1.1 | 1.1 |
| −4 | 1.1 | 1.3 | 1.5 | 1.6 | 1.5 | 1.3 | 1.1 |
| −8 | 4.9 | 2.3 | 2.2 | 2.2 | 2.2 | 2.3 | 4.9 |

| Over the 35 test points | Planned | Built |
|---|---|---|
| Median | 8.21 | 1.55 |
| Largest | 16.83 | 4.94 (the four corner points) |
| Points at 2 or below | 9 | 21 |
| Plate center (0, 0) | 1.08 | 1.49 |

## What the move costs

- **The center gets worse, from 1.08 to 1.49.** At the center the layout is
  symmetric, $G^\mathsf{T} G$ is diagonal, and the factor splits by axis:
  $F_x = 1 / (2\,|u_x|)$ and $F_y = 1 / (2\,|u_y|)$.

  | | $\lvert u_x \rvert$ | $\lvert u_y \rvert$ | $F_x$ | $F_y$ | $F$ |
  |---|---|---|---|---|---|
  | Planned | 0.83 | 0.55 | 0.60 | 0.90 | 1.08 |
  | Built | 0.93 | 0.36 | 0.54 | 1.39 | 1.49 |

  From the center the built discs lie mostly to the left and right, so $x$ is
  resolved slightly better and $y$ clearly worse.
- **Earlier reflections.** Each disc is 2 cm from a short edge. The reflection
  from that edge follows the direct wave after 0.09–0.18 ms, instead of
  0.3–0.6 ms.
- **Longer paths.** The center is 13.9 cm from every disc instead of 6.0 cm, so
  the wave arrives weaker and more spread out.

Corner positions, (±13, ±8.3) cm, would be better still (median 1.16, largest
1.38), but the feet stand there. Where the discs are now, a foot may be at most
2.5 × 2.5 cm to keep 6.5 mm clear of a disc.

## What the factor means in centimeters

An illustration with assumed numbers: a timing error of 20 µs (two ADC sample
periods) and a wave speed of 300 m/s give $v\,\sigma_t$ = 0.6 cm. The position
error is then 0.6 cm × $F$: about 0.9 cm at the center and 3 cm at the corner
points with the built positions, against up to 10 cm with the planned ones. The
real timing error is not known yet; test T10 measures it.

## What the model leaves out

- **Dispersion.** Bending waves have no single speed; it depends on frequency.
  The model takes one known $v$.
- **Reflections.** A reflected wave that arrives soon after the direct one can
  disturb the onset.
- **Unequal errors.** The model gives every disc the same timing error. A far
  disc sees a weaker, more spread-out onset and probably times it worse.
- **Disc size.** A disc is 27 mm wide; the model treats it as a point.

The factor therefore ranks layouts and does not predict the final accuracy. The
ranking here is not close (median 8.2 against 1.55).

## Reproducing the numbers

```sh
python3 report/scripts/model_curves.py
```

prints the factor for both layouts under "arrival-time method" and writes the map
used for the report's figure. The function is `hdop()` in that file:

```python
def hdop(x, y, discs=None):
    rows = []
    for px, py in (discs or PIEZOS):
        d = math.hypot(x - px, y - py)
        if d < 1e-9:
            return float("nan")          # undefined exactly at a disc
        rows.append(((x - px) / d, (y - py) / d, 1.0))   # (u_x, u_y, 1)
    gtg = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    c = _inv3(gtg)                       # (G^T G)^-1
    return math.sqrt(c[0][0] + c[1][1])
```

The result was checked with a second, independent implementation; the two agree.

## Where else this appears

- `Final_Proposal_v2_EN.md` §2 and §6 (method 2c): the positions and the summary.
- Report §10 (method 2c): equation, map, table and consequences. Appendix F: the
  change in the design history.
- `docs/bench/tests/t10_piezo_time.md`: the path lengths and expected time
  differences that follow from the positions.
- `host/bench/capture.py`, `PIEZO_POS_CM`: the positions used for the wave-speed
  fit.
