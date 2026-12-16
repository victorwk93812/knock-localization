# t10_piezo_time — T10 and T11: arrival times and ring-down

**Proves (T10):** the piezo nearest to a knock fires first, a center knock arrives
at all four at nearly the same time, and the time differences give a wave speed.
**Measures (T11, long window):** how long the plate rings after a knock, which
sets the minimum time between knocks.

## You need

- t09 passing.
- The four discs **glued to the underside of the plate** at their positions, brass face
  against the plate, and
  the plate on its feet. Positions in cm from the plate center, x along the
  30 cm edge, as seen from above:
  P0 (+13, −5), P1 (+13, +5), P2 (−13, +5), P3 (−13, −5); P0 on A0, P1
  on A1, and so on. Each disc is 2 cm from a short edge; P0 and P1 share the
  right short edge, P2 and P3 the left one. (Numbering of 10 December 2026:
  until then P0 and P2 were at each other's places.)
- The disc positions and the center marked on the top face.

## Geometry and what it predicts

The distances that matter, and the time a wave front needs for them at the
group speed the theory gives for 2–8 kHz (225–451 m/s). These times are
computed, not measured: the test is what measures the speed, and the raw
onset may travel slower than this band.

| Knock | Path differences between discs | Expected time difference |
|---|---|---|
| Beside P*k* | The disc on the same short edge is 10 cm away (P1 for P0, P0 for P1, P3 for P2, P2 for P3); the two on the other short edge 26 cm (the one at the same y) and 27.9 cm (the diagonal one) | Same edge: 0.2–0.4 ms after P*k*. Other edge: 0.6–1.2 ms after P*k*, the two of them within about 0.1 ms of each other |
| Center | All four discs are 13.9 cm away | Near 0. A knock 1 cm off the mark changes two paths by up to 2 cm between them: 45–90 µs |
| (−8, +4) | P2 5.1 cm, P3 10.3 cm, P1 21.0 cm, P0 22.8 cm | P3 0.1–0.2 ms, P1 0.35–0.7 ms, P0 0.4–0.8 ms after P2 |

So for a knock beside P*k* the order is: P*k*, then its neighbor on the same
short edge, then the two discs on the other short edge (their order between
themselves may vary):

| Knock beside | First | Second | Last two |
|---|---|---|---|
| P0 (+13, −5) | P0 | P1 | P3 (26 cm), P2 (27.9 cm) |
| P1 (+13, +5) | P1 | P0 | P2 (26 cm), P3 (27.9 cm) |
| P2 (−13, +5) | P2 | P3 | P1 (26 cm), P0 (27.9 cm) |
| P3 (−13, −5) | P3 | P2 | P0 (26 cm), P1 (27.9 cm) |

## Wiring

Same as [t09](t09_piezo_dc.md). The accelerometers may stay connected; this test
ignores them.

## Steps — T10

1. Terminal 1, from `host/`, **first**:

   ```sh
   uv run bench/capture.py --port /dev/ttyACM0 --out ../data/bench
   ```
2. Terminal 2, from `firmware/`:

   ```sh
   cargo run --release --bin t10_piezo_time   # plain test
   cargo run --release --bin t10_piezo_time | tee ../docs/bench/results/$(date +%F_%H%M%S)_t10.log   # same test, log saved
   ```

   The second line also saves the log; `date` puts the time, to the second, in
   the file name (see [results](../results/README.md)).
   Options for this test go after the binary name, before any `|`:

   - `--features knock-bench/quick` (short run for a first check)
   - `--features knock-bench/long-window` (about 500 ms per knock, for ring-down)
   - Several at once, separated by commas, in one `--features`

3. LED2 on = armed. Knock **on the top face right beside P0's mark**, on the
   side toward the plate center (the short edge is only 2 cm from the mark),
   3 times. After each
   knock wait for LED2 to come back on (about 0.4 s). Then P1, P2, P3, in that
   order, so you know which knock numbers belong to which disc.
4. Hold the blue button half a second. Stop the script. This is file 1.
5. Start script and test again; knock **at the plate center** 10 times; finish
   the same way. This is file 2. (I8 hangs under the center: knock on the center
   mark, always on the same spot, within about 1 cm.)
6. **Wave speed, file 3.** A center knock is equally far from all four discs, so
   it cannot give a speed. Record one more file with 10 knocks at a single marked
   off-center point whose four distances to the discs all differ, for example
   the test-grid point (−8, +4) cm, then:

   ```sh
   uv run bench/capture.py --replay ../data/bench/<file3>.csv --known-pos=-8,4
   ```

   Write negative coordinates with `=` as shown. Every knock in the file must be
   at that one point; the script applies the position to all of them. The
   script fits a straight line through the four (distance, onset time) pairs.
   At (−8, +4) the distances run from 5.1 to 22.8 cm, so the line is well
   determined and its residual says whether one speed describes all four
   paths. A point on an axis of the plate, such as (−10, 0), gives only two
   different distances (5.8 cm twice, 23.5 cm twice): a speed, but no check.

## Steps — T11 (ring-down)

```sh
# terminal 1, host/ — first
uv run bench/capture.py --port /dev/ttyACM0 --out ../data/bench
# terminal 2, firmware/
cargo run --release --bin t10_piezo_time --features knock-bench/long-window   # plain test
cargo run --release --bin t10_piezo_time --features knock-bench/long-window | tee ../docs/bench/results/$(date +%F_%H%M%S)_t10_long-window.log   # same test, log saved
```

Knock a few times at different places, including a hard knock. Each capture now
covers 500 ms and takes about 0.8 s to send. Finish with the blue button.

## What you get

Per knock, in the log and from the script:

```text
onset times [us] relative to the trigger, and relative to the earliest channel
knock   src    t0   t1    t2    t3   dt0  dt1   dt2   dt3        order
    1    fw  21.5  5.0  81.4  94.0  16.5  0.0  76.4  89.0  P1 P0 P2 P3
```

(The numbers are from the synthetic sample `host/tests/data/t10_piezo_time.csv`,
a knock at (2, 1) cm with a speed of 500 m/s, which is 12.5, 11.7, 15.5 and
16.2 cm from P0 to P3; they show the format, not what the plate will give.)

`order` lists the discs from first to last arrival. With `--known-pos` the script
adds the four distances, per knock the speed and the `fit residual` in µs, and
`median v_eff = … m/s`. In long-window mode it prints the ring-down per
channel in ms and `longest ring-down … ms: refractory period must be longer`.

**The trigger.** A knock is captured when one channel has been more than 60
counts from its baseline, on the same side, for **3 samples in a row** (30 µs).
A single sample beyond the threshold does not count: the inputs carry spikes
one sample wide, up to about 64 counts, several hundred per second (see the
t09 notes in [../STATUS.md](../STATUS.md)), and a knock lasts milliseconds.
The trigger time, `t_us = 0` in the CSV and the zero of the onset times, is
the **first** of the three samples, so asking for three does not shift any
time. The same rule decides when the plate is quiet enough to arm again.

**The onset** of a channel is the first sample, from 0.5 ms before the
trigger time on, that begins 3 samples in a row outside that channel's own
noise band (8 σ, at least 6 counts) on the same side. It is interpolated
between samples and corrected for the 2.5 µs between channels. The noise band
(mean and σ) comes from the first 0.5 ms of the window, −1 ms to −0.5 ms.
One-sample spikes there are left out of σ (one spike of 64 counts would
otherwise raise the band from about 8 to about 50 counts), and a spike later
on is not taken for an arrival. `capture.py` uses the same rule when it
computes onsets itself (`src` = `host`).

**The first channel's onset is normally negative.** The trigger asks for 60
counts, the onset for much less, so on the disc that triggered the signal
passes the onset level first and the trigger level a little later: its onset
lies before `t_us = 0`. That is why the last 0.5 ms before the trigger (the
*guard*, 50 samples; `ONSET_GUARD` in `knock_drivers::piezo`,
`ONSET_GUARD_SAMPLES` in `capture.py`) are neither part of the noise band nor
skipped by the search. Until this was changed the search began at the trigger,
the first channel's onset could not be earlier than 0, and the knock's first
samples counted as noise: every time difference to the nearest disc came out
too small, by the time that disc's signal needs from the onset level to the
trigger level.

The 0.5 ms come from the t09 recordings of 10 December 2026, which are taps
on the discs on the bench, not knocks on the plate: there the onset lies 0.8
to 27.7 samples before the trigger in the 35 quiet windows that fire at the
trigger row (median 3.0; hard taps within 17.4), and 38.9 samples at most.
Weak signals rise longest. **To check on the plate:** look at the first
channel's onset times in the first t10 files. If they come near −500 µs, or
the plots show a channel moving before −500 µs, the guard is too short for
plate knocks (see "If it fails"); the guard and the 1 ms before the trigger
are then both too short and have to grow together.

The peaks in the log and in the script's table are raw samples; on a channel
with a weak signal a peak near 64 counts can be a spike. In long-window mode
each row holds the sample furthest from the baseline after a 3-point median,
which removes one-sample spikes, so a spike late in the window is not taken
for ringing.

## Pass

**T10** (you judge these; the firmware cannot know where you knocked):

- Knocks beside P*k*: P*k* is first in `order`, every time. (The disc on the
  same short edge should be second; this is not a pass criterion, but if a
  disc on the other short edge is second, look for crossed wires.)
- Center knocks: the four onsets lie within about 100 µs of each other. The
  center is equally far from the four discs by symmetry, so this limit does
  not depend on where the discs are; it does depend on hitting the mark (see
  the table above) and on four equally good glue joints, because the wave now
  travels 13.9 cm to each disc and arrives weaker and more spread out than
  over a short path.
- A wave-speed estimate that is stable from knock to knock.

The firmware's own `RESULT` only checks that at least one knock was captured,
every knock gave an onset on all four channels, and no samples were lost.

**T11:** every channel settles within the 500 ms window (no `inf`). The refractory
period is the longest ring-down plus a margin.

## Write down

Arrival order per disc (first and second); center spread in µs; v_eff, the
knock position it was measured at and the fit residual; longest ring-down; file names.

## If it fails

| Symptom | Likely cause |
|---|---|
| The wrong disc is first | Wires to A0–A3 crossed, or the discs are not at the positions listed. Tap each disc and watch which channel peaks (t09) |
| The right disc is first, but a disc on the other short edge is second | The two channels of one short edge are crossed with those of the other, or the knock was nearer the middle of the plate than the disc |
| One channel has no onset (`nan`) | Weak signal on that disc: poor glue joint or cracked disc. Compare peaks between channels |
| One channel always late by a similar amount | That disc is poorly coupled (thick glue, air bubble) |
| Center knocks are not symmetric | You are not knocking at the center (a knock 1–2 cm off already shifts the arrivals measurably), or one disc is misplaced |
| Speed estimates scatter widely | Knock position not repeatable, or onsets found on noise: look at the saved plots |
| Speed is steady but the fit residual is large (a good fraction of the time differences) | The onsets of the far discs are not travelling at the speed of the near ones (dispersion: the far discs see a weaker, more spread-out front), or `--known-pos` is not where you knocked |
| The first channel's onset is 0 or later on a knock beside a disc | Expected only with firmware from before the guard (it could not report a negative onset). With the present firmware: that channel was already moving in the first 0.5 ms of the window, see the next row |
| The plots show a channel already moving before −500 µs; its onset is late (often after the trigger) or `nan` | The signal needed more than 0.5 ms from the onset level to the trigger level: a weak or far knock (center knocks are the likely case). Its first samples are in the noise band and widen it. Knock harder or with a knuckle; if it stays, report it: the guard (0.5 ms) and the 1 ms before the trigger are constants in the firmware and have to grow together |
| Center knocks: onsets at the very start of the window, or the plots show the signal already moving before −1000 µs | The wave reached the discs more than 1 ms before any channel crossed the trigger threshold, so the start of the knock is outside the window. Knock harder or with a knuckle; if it stays, report it (the 1 ms before the trigger is a constant in the firmware) |
| Ring-down `inf` | Still ringing after 500 ms: check that the plate stands on all four feet and no cable rests on it |
| `samples lost while armed` | Report it; the firmware could not keep up |
| Knocks reported while nobody knocks | Not one-sample spikes: the trigger ignores those. A disturbance at least 3 samples wide: hum from the laptop charger (run on battery), or someone touching the table. Run [t09](t09_piezo_dc.md) and look at its spike lines |
