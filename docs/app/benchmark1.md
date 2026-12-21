# knock_live — Benchmark 1 on the board

Firmware for Benchmark 1 of `Final_Proposal_v2_EN.md` (§4.2–4.4, §5.1): knock on
the plate, and the board says which of the nine zones was hit.

> **State on 21 December 2026.** The default build is the **demo
> configuration**: the settings that ran on the board on 16 December 2026
> (peak feature, `RATIO` 1.05, the gains of that day). A second zone feature,
> the **early RMS**, is in the firmware behind the Cargo feature `early-rms`.
> It ran on the board on 17 December 2026 and showed **no clear advantage**
> over the peak, which stays the default: see
> [The zone feature](#the-zone-feature-demo-configuration-and-candidate).
> On 18 December 2026 the trained classifier on the laptop ran live beside
> the board's rule: better at the sensor marks, worse for knocks spread over
> the whole cell; see [Live on 18 December](#live-on-18-december-2026).

This is the minimum version for the first demo: accelerometers only. What is
left out is listed [at the end](#not-in-this-version).

## What it does

1. Every 20 ms it reads all nine BMI160s (the same readout as `t07_capture`).
2. When any sensor sees more than **300 mg** of dynamic acceleration (the
   acceleration with gravity taken off), that is a knock.
3. It waits until every sensor has its window: 4 samples before and 16 from the
   trigger on (−10 ms … +37.5 ms at 400 Hz).
4. For each sensor it takes the amplitude A_i of that window and multiplies it
   by that sensor's gain c_i. A_i is the **peak** dynamic acceleration over the
   whole window (the default) or, built with `--features early-rms`, the **RMS** of
   the dynamic acceleration over the first 4 samples from the trigger on.
5. **zone = the sensor with the largest c_i · A_i.** Zone number = sensor number
   (I0…I8, proposal §2).
6. **Crosstalk guard:** the zone is accepted only if the largest value is at
   least **1.05 ×** the second largest (1.10 × with the early RMS). Otherwise
   the answer is "uncertain" (`?`).
7. It sends `HIT`, then `FEAT`, and flashes LED2 for 100 ms.
8. No new knock is accepted for 300 ms after a trigger.

It runs until the board is reset. There is no button handling.

## Flash and run

From `firmware/`:

```sh
cargo run --release -p knock-app --bin knock_live
```

This builds, flashes and shows the log (defmt over RTT) in that terminal. The
lines for the host program come out of the ST-LINK virtual COM port
(`/dev/ttyACM0` on Linux) at **921600 baud, 8N1**. The program does not need the
log terminal: once flashed, it starts by itself whenever the board is powered.

Before the first run the array should pass t02 (all sensors answer) and t04
(the 20 ms readout holds). Run t06 on the mounted plate for the trigger
threshold and T7 for the gains.

## Lines on the virtual COM port

One text line per item, each ending in `\n`. The exact text is fixed by unit
tests in `firmware/knock-drivers/src/zone.rs`.

```text
# knock_live 0.2.0 thr_mg=300.0 ratio=1.05 gains=1.0890,1.0780,1.1250,0.9800,1.0050,0.9960,0.8780,0.9550,1.2120 feature=peak
# status sensors=111111111 i2c_errors=0 bus_recoveries=0 reinits=0
HIT:3
FEAT:1,101.2,80.4,512.9,1630.5,498.0,77.3,64.0,95.1,240.6,nan,nan,nan,nan,nan,nan,nan,nan
HIT:?
FEAT:2,90.0,85.5,700.3,812.4,301.9,66.6,nan,70.2,410.0,nan,nan,nan,nan,nan,nan,nan,nan
# knock 3 saturated on I3
```

| Line | Meaning |
|---|---|
| `# knock_live <version> thr_mg=<f> ratio=<f> gains=<c0>,…,<c8> feature=<name>` | The settings in use. `thr_mg` has one decimal, `ratio` two, each gain four. The last field says what A_i is: `feature=peak`, or `feature=early_rms samples=<N>` (N = number of samples from the trigger on). Built with `--features early-rms`, the line is `# knock_live 0.2.0 thr_mg=300.0 ratio=1.10 gains=1.0000,…,1.0000 feature=early_rms samples=4`. A line that ends after the gains comes from firmware before 17 December 2026, which used the peak; the host programs still read it. Sent at start-up, before the sensors are set up, and **again every 5 s** while no knock is being collected, so a host program attached late learns the settings within 5 s. |
| `HIT:<zone>` | `0`…`8`, or `?` when no zone was chosen: the guard rejected the knock, or no sensor delivered a window. Sent first, as soon as the decision exists. |
| `FEAT:<n>,<A0>,…,<A8>,<t0>,<t1>,<t2>,<t3>,<P0>,<P1>,<P2>,<P3>` | `n` = knock number, from 1. `A_i` = c_i · A_i in mg with one decimal, peak or early RMS as the settings line says; `nan` for a sensor that is absent or has no complete window. The eight piezo fields are always `nan` in this version. 17 values after the number. |
| `# knock <n> saturated on I<k>` | An axis of that sensor reached 15.5 g in the window (full scale is 16 g), so its A_i is too small. The knock is classified all the same. Several sensors are listed with spaces: `# knock 3 saturated on I3 I4`. Sent after the knock's `FEAT` line. |
| `# status sensors=<9 × 0/1> i2c_errors=<n> bus_recoveries=<n> reinits=<n>` | One character per sensor, I0 first: `1` = being read, `0` = not. Sent after every `# knock_live` line, and when the sensors, the bus recoveries or the re-initialisations change (at most once per second). |
| `# restarted by the watchdog: …` | Once after a reset by the watchdog: the previous run hung. |
| any other `# …` | A comment for people. Host programs ignore lines that start with `#` and that they do not know. |

Rules a host program can rely on:

- Every knock gives exactly one `HIT` line followed by one `FEAT` line. The
  knock number is only in `FEAT`.
- Knock numbers start at 1 after every reset. A `FEAT` number that goes back to
  1 means the board restarted.
- No line is longer than 191 characters plus the `\n` (checked at compile time
  against `CSV_LINE_CAP`; the settings line is at most 173).
- `#` lines can appear between any two knocks, but never between a knock's
  `HIT` and its `FEAT`.

## Settings

All in `firmware/knock-app/src/config.rs`. Change a value, build, flash. The
threshold, the ratio, the gains and the feature are checked when the firmware
is built (threshold above 0 and at most 16 000 mg, ratio from 1 to below 10,
gains from 0.01 to 100, `FEATURE_SAMPLES` from 1 to `POST`).

`RATIO`, `GAINS` and the feature are not set one by one: the switch
`EARLY_RMS` picks all three, so the ratio and the gains of one feature cannot
be combined with the other. The switch is not edited in `config.rs`: it is
the Cargo feature `early-rms` of `knock-app`, off by default, so comparing
the two leaves no changed file:

```sh
cargo run --release -p knock-app --bin knock_live                        # peak (default)
cargo run --release -p knock-app --bin knock_live --features early-rms   # early RMS
```

| Constant | Value | Set it from |
|---|---|---|
| `TRIGGER_MG` | 300.0 mg | **t06** on the mounted plate: well above the suggested threshold it prints (5 × the median noise) and above what the noisiest sensor needs. Keep it equal to the trigger of t07, so the gains from T7 belong to the same trigger |
| `EARLY_RMS` | `false`; `true` with `--features early-rms` | The switch, derived from the Cargo feature `early-rms`; not edited. `false`: peak, `RATIO_PEAK`, `GAINS_PEAK` (the demo configuration). `true`: early RMS, `RATIO_EARLY_RMS`, `GAINS_EARLY_RMS` |
| `FEATURE_SAMPLES` | 4 samples (10 ms) | Only with `EARLY_RMS`. The T7 recordings of 16 December 2026: the table below |
| `RATIO_PEAK` | 1.05 | Set on the board on 16 December 2026. Proposal §5.1 expected 1.2–1.5; on the plate a neighbour's peak is 70–95 % of the nearest sensor's. 1.0 switches the guard off |
| `GAINS_PEAK` | 1.089, 1.078, 1.125, 0.980, 1.005, 0.996, 0.878, 0.955, 1.212 | **T7** of 16 December 2026 (the host's gain-solve prints the line to paste in), with I3 and I4 adjusted by hand from 0.713 and 0.954. That run did not meet the T7 criterion: see below |
| `RATIO_EARLY_RMS` | 1.10 | The T7 recordings: an energy ratio of 1.21. On the board on 17 December 2026: 78 correct, 8 uncertain, 4 wrong of 90 |
| `GAINS_EARLY_RMS` | all 1.0 | Uncalibrated: the T7 gains were solved from whole-window peaks and do not apply |
| `REFRACTORY` | 300 ms | **T11** (t10 with the long window): at least the plate's ring-down time |
| `PRE`, `POST` | 4, 16 samples | Proposal §4.2; the same as t07. `POST` is the largest part of the latency |
| `COLLECT_TIMEOUT` | 200 ms | As t07: after this the knock is decided with the windows that are complete |
| `FAIL_ROUNDS` | 3 | Not from a test. A sensor whose readout fails this many rounds in a row is taken out and probed |
| `PROBE_INTERVAL`, `PROBE_BACKOFF` | 500 ms, 2 s | As **t13** |
| `REINIT_RETRY` | 5 s | Not from a test. Wait before the next attempt on a sensor that answers but cannot be set up |
| `SETTLE` | 100 ms | As **t05**, where it is a guess |
| `WATCHDOG_TIMEOUT` | 2 s | As **t13** |
| `BANNER_EVERY` | 5 s | Not from a test |
| `LED_FLASH` | 100 ms | Not from a test |

The 20 ms readout period, the 1 s "silent" limit and the 1 s back-off between
re-initialisations come from `knock_bench::imu` and are shared with the bench
tests.

## The zone feature: demo configuration and candidate

### Demo configuration (default)

A_i is the peak of |a − gravity| over the whole window, with the ratio and
the gains that were on the board on 16 December 2026. What is known about it:

- T7 of that day did not meet its symmetry criterion (centre knocks after
  calibration: I2/I6 = 1.246 and a corner spread of 38.7 %, where less than
  10 % is asked; knock-to-knock CV up to 29.3 %). The gains are therefore not
  a calibration in the sense of T7; I3 and I4 were then adjusted by hand.
- A 90-knock evaluation with `evaluate.py` on that day gave 93.3 %
  (84 correct, 4 uncertain, 2 wrong), with `RATIO` = 1.05 and I4 = 0.954 as
  recorded in its settings line. There is no full evaluation with I4 = 1.005, the value in the
  firmware now.

### Candidate: the early RMS (`--features early-rms`)

A_i is the RMS of |a − gravity| over the first 4 samples from the trigger
sample on (0 … +7.5 ms), in mg, with the same gravity baseline as the peak
(the mean of the 4 pre-trigger samples). Proposal §4.3 names the window energy
as a feature next to the peak: this is that feature, restricted to the first
10 ms and written as an amplitude (the RMS is the square root of the energy
per sample, so the ratio of two RMS values is the square root of the ratio of
the energies, and a gain multiplies it as it multiplies the peak).

Why: on the assembled plate the nearest sensor is the loudest only at first.
In the T7 recordings of 16 December 2026 its peak is at sample 0, 1 or 2 in
208 of 220 knocks. After about 10 ms the whole plate rings and the sensors at
antinodes are as loud as the nearest one.

The evidence is those recordings: 11 files of 20 knocks, each knocked 2 cm
beside one sensor or on the centre mark. No gains, the largest value wins:

| A_i | Knocked sensor named, of 220 |
|---|---|
| peak of \|a − gravity\|, whole window (the default feature) | 167 (75.9 %) |
| peak, samples 0…2 | 192 (87.3 %) |
| energy Σ \|a − gravity\|², whole window | 197 (89.5 %) |
| **energy, samples 0…3 (the early RMS)** | **216 (98.2 %)** |
| energy, samples 0…4 / 0…5 | 213 / 214 |
| energy, samples 0…2 | 206 |

With the energy over samples 0…3, the knocked sensor's value is 1.65 times
the largest other one in the median (10th percentile 1.18); with the peak,
1.16 (0.91). As a guard on the energy ratio, 1.2 gives 195 correct, 25
uncertain and none wrong; 1.1 gives 204, 13 and 3. `RATIO_EARLY_RMS` = 1.10
is the RMS form of an energy guard of 1.21.

The 220 knocks include two recordings beside I5. The person who recorded
them has since confirmed that only the later one is the I5 run. Without the
other one (200 knocks) the peak names the knocked sensor in 158 (79.0 %) and
the energy over samples 0…3 in 196 (98.0 %); the guard at 1.2 gives 175
correct, 25 uncertain and none wrong. The conclusion is the same.

**On the board, 17 December 2026.** One person, 90 knocks with each build in
the same session, firmware 0.2.0, `host/live/evaluate.py`:

| Build | Correct | Uncertain | Wrong | Accuracy |
|---|---|---|---|---|
| peak, `RATIO` 1.05, demo gains (default) | 77 | 3 | 10 | 85.6 % |
| early RMS, 4 samples, gains 1.0, `RATIO` 1.10 (`--features early-rms`) | 78 | 8 | 4 | 86.7 % (95.1 % of the 82 answered) |

With the guard off in a replay: 79 correct for the peak
against 84 for the early RMS.

Conclusion: no clear advantage on the board. The early RMS gave fewer wrong
answers and more uncertain ones, and one more correct knock of 90; the 98 %
of the T7 recordings was not reproduced. The peak stays the default.

**What limits the numbers of the recordings above:**

- They come from recordings analysed on a PC, not from a run on the board.
- It is one data set, and the feature, the number of samples and the ratio
  were chosen on it. The evaluation on the board did not confirm them.
- The knocks were 2 cm beside the sensors (and on the centre mark), not spread
  over the cells.
- The files were not labelled while recording; which of two recordings is
  the I5 run was confirmed afterwards by the person who recorded them.
- The windows are cut around the first threshold crossing of any sensor, and
  the sensors are aligned to about ±1 sample. Four samples is therefore a
  narrow window; in the recordings, starting one sample earlier gives the same
  216, starting one sample later gives 131 (of the 200 knocks: 196, and
  126).
- There are no gains for it.

To evaluate it again: flash with `cargo run --release -p knock-app --bin
knock_live --features early-rms` (no file is edited), check that the
settings line ends in `feature=early_rms samples=4`, and run
`host/live/evaluate.py` as for the default. The JSON result stores the feature
with the other settings, so the two runs can be told apart.

A test in `firmware/knock-drivers/src/zone.rs` holds 36 of the recorded knocks
(`testdata/t07_windows.csv`: every fifth knock of the nine runs beside a
sensor): the early RMS names the knocked sensor in 35, the peak in 27. The
same feature for analysis on the host is `early_rms` in
`host/bench/capture.py`; a test checks that both give the same values.

## Latency

Target: knock to reaction on screen within 100 ms. The firmware's part, from
the first sample over the threshold to the last byte of `HIT` leaving the MCU:

| Step | Time |
|---|---|
| The rest of the window: 15 more samples at 400 Hz | 37.5 ms |
| The sensors are not synchronised: the last sample of the latest one | 0 … 2.5 ms |
| Waiting for the next readout round to start | 0 … 20 ms |
| That round: reading all nine FIFOs (t04 of 2026-12-05: 13.2 min, 14.4 average, 19.4 max) | 13 … 19 ms |
| Cutting nine windows, nine peaks, the decision | well under 1 ms (not measured) |
| The `HIT` line: 6 bytes at 921600 baud | 0.07 ms |
| **Total** | **about 51 ms at best, 63 ms typical, 80 ms at worst** |

Typical is the sum of the rows with each wait at its middle and the round at
its average: 37.5 + 1.25 + 10 + 14.4 + 0.07 = 63.2 ms.

Nothing waits between the decision and the `HIT` line; the log line and `FEAT`
come after it.

On top of this, and not in the firmware's hands: the time from the physical
knock to the first sample over the threshold (up to one sample, 2.5 ms, plus
the sensor's filter delay, not measured), the ST-LINK's USB forwarding, and the
host's next screen frame (up to 17 ms at 60 Hz). So the target is met typically
but with little to spare.

Later than this, in these cases only:

- **A sensor is being re-initialised** when the knock arrives: that holds the
  loop for about 42 ms, once. No re-initialisation is *started* while a knock
  is being collected.
- **The bus hangs** (a transfer times out): 100 ms per stuck transfer.
- **A sensor delivers frames, but too few** for its window: the knock waits up
  to 200 ms (`COLLECT_TIMEOUT`). A sensor that has stopped delivering
  altogether is not waited for.

The way to make it faster is a shorter `POST`. The early RMS needs only the
samples up to +7.5 ms, so a version that decides with it alone could wait for
4 samples instead of 16: the first row of the table would be 7.5 ms instead
of 37.5 ms, about 30 ms less. This version does not do that: the window and
the timing are the same with either feature, and the saturation check looks
at the whole window.

## When a sensor fails

A missing or failing sensor never stops the program. Its value is `nan` in
`FEAT`, it cannot win, and its character in `# status` is `0`. Knocks in its
zone are then given to a neighbour or come out as `?`.

| What happens | What the firmware does |
|---|---|
| A sensor is absent at start-up | Left out; probed every 500 ms and set up when it answers |
| A readout fails (NACK, bus error) | Tried again in the next round; the sensor's buffer keeps the data. After 3 failed rounds in a row the sensor is taken out and probed every 500 ms |
| A transfer times out (bus stuck) | The round stops, the bus is recovered (9 clock pulses + STOP), and that sensor is taken out and probed: after 500 ms, then every 2 s for as long as probing it hangs the bus again |
| A sensor answers but has sent no data for 1 s (it has usually reset itself after a supply dip) | Its registers are logged (`DIAG` line), then it is reset and set up again (about 42 ms). If that fails it is taken out and tried again after 5 s |
| A sensor comes back | Reset and set up again; its data is used after 100 ms |
| The program hangs for more than 2 s | The watchdog resets the board; the program starts again and sends `# restarted by the watchdog` |

Each of these is logged on defmt when it happens. The host sees the effect in
`# status`.

Limits:

- **If the multiplexer is absent at start-up**, I1…I7 stay out until the board
  is reset (the firmware then looks for I0 at 0x68 and I8 at 0x69 directly on
  the bus, as t07 does for T8).
- **A module that has switched to SPI** cannot be recovered by the firmware
  (see `docs/bench/STATUS.md`, "Known limits").
- The limits of t13 apply: the multiplexer's reset pin is not wired, and the
  watchdog also runs while a debugger halts the program.
- **At 100 kHz** (`--features knock-bench/i2c-100k`) it builds, but the bus is
  too slow to read nine sensors every 20 ms.

## Not in this version

Next steps, in the order they matter for the benchmarks:

1. **Piezo features** (`t0…t3`, `P0…P3` in `FEAT`) and the piezo trigger. Needs
   a trigger that ignores 60 Hz interference first (`docs/bench/STATUS.md`,
   notes on t09).
2. **Collection mode:** the raw windows of every knock, for the Benchmark 2
   dataset. Until then, `t07_capture` records raw accelerometer windows.
3. **Table-bump rejection** with the onboard LSM6DSL (proposal §4.2, T12). Until
   then, a bump on the table that exceeds 300 mg on a sensor counts as a knock.
4. **Wi-Fi** output (optional in the proposal).

Also not done: the z-axis peak of proposal §4.3, the window energy over the
whole window (the early RMS is the energy of the first 10 ms; the firmware
computes one of peak and early RMS per build, not both), and BMI160
sensor-time stamps.

## First run: what to look at

Written before the first run on the board; it applies to either feature.

1. **The log after flashing:** `=== knock_live 0.2.0 ===`, one line per sensor
   (`ready` / `MISSING` / `NOT READY`), `9 of 9 sensors ready`, then
   `ready: knock on the plate`.
2. **The serial port:** the `# knock_live` line right after a reset, then
   `# status sensors=111111111 …`, both again every 5 s.
3. **A knock in each zone:** `HIT:<that zone>`, a `FEAT` line with nine numbers
   and eight `nan`, LED2 flashes. Some zones may come out wrong or as `?`:
   count them with `host/live/evaluate.py`.
4. **No `HIT` without a knock.** If there are, the trigger is too low for a
   sensor (t06), or a sensor is being re-initialised: look for
   `back in service` just before it in the log.
5. **One knock, one `HIT`.** Two for one knock means the plate rings longer
   than 300 ms (`REFRACTORY`, T11).
6. **Latency:** the log line `knock <n>: …` has a timestamp; a logic analyzer
   or the host's own clock is needed for the full path. The budget above uses
   t04's loop times, not a measurement of this program.
7. **Unplug a sensor and plug it back in:** its character in `# status` goes to
   `0` and back to `1`, the others keep working, and no
   `# restarted by the watchdog` appears.
8. **Stopping the log terminal (Ctrl-C) while the program runs:** the program
   must keep sending `HIT` lines. If it stops for 2 s and restarts (a
   `# restarted by the watchdog` line), the log channel blocked it. Not
   expected, but not tried.
9. **`# knock <n> saturated`** on a hard knock right on a module is expected.
   On ordinary knocks it means the knocks are too hard for the 16 g range.

## Variant: trained zone classifier

Added on 17 December 2026, on the laptop only. The firmware and its `HIT`
line are unchanged; this is a second way to read the `FEAT` line, switched on
with `--classifier` in `host/live/evaluate.py` and `host/live/knock_live.py`.
How to train and use it: [`host/live/README.md`](../../host/live/README.md),
"The trained zone classifier".

**It is not the rule of the proposal.** The proposal defines Benchmark 1 by
"the sensor with the largest amplitude wins", and the board keeps doing that.
The classifier is a trained method: it needs labelled knocks from this plate
before it can answer, and what it has learnt belongs to this plate.

### Method

1. Remove the gains: `A_i` = (value in the `FEAT` line) / `c_i`, with the
   gains `c_i` of the board's settings line. A model therefore does not depend
   on the gains that were on the board.
2. Features: `x_i = ln(A_i / (A_0 + … + A_8))`, the share of each sensor in
   the sum, as a logarithm. The strength of the knock drops out.
3. Standardise each feature (mean 0, variance 1 over the training knocks),
   then multinomial logistic regression with scikit-learn's default
   regularisation (L2, C = 1): nine weights and one bias per zone. Nothing was
   tuned.
4. The answer is the zone with the largest probability; `?` when that
   probability is below 0.40 (see below).

A model is tied to the amplitude it was trained on: a `peak` model refuses
`early_rms` lines and the other way round.

### What was measured

Three evaluation sessions on the assembled plate, 90 knocks each, 10 per zone
in shuffled order, all on the sensor marks (the zone centres):

| Session | Feature | Gains on the board | File |
|---|---|---|---|
| 16 December, 15:29 | peak | I4 = 0.954, the others as in "Settings" | `docs/app/results/2026-12-16_152935_eval.json` |
| 17 December, 16:40 | peak | as in "Settings" (I4 = 1.005) | `data/live/2026-12-17_164022_eval.json` (not in git) |
| 17 December, 16:57 | early RMS, 4 samples | all 1 | `data/live/2026-12-17_165730_eval.json` (not in git) |

Correct answers out of 90, all computed offline by `host/live/train_zones.py`
from the amplitudes of these files. "Largest sensor" is the plain rule without
the board's `?`; "board" is what the board answered in the session, with its
crosstalk guard (a `?` counts as not correct). The classifier column is
without `?`.

| Test | Board (its `?`) | Largest sensor, gains as sent | Largest sensor, gains removed | Classifier |
|---|---|---|---|---|
| 16 Dec, leave-one-out | 84 (4) | 86 | 87 | **90** |
| 17 Dec peak, leave-one-out | 77 (3) | 79 | 75 | **87** |
| 17 Dec early RMS, leave-one-out | 78 (8) | 84 | 84 | **86** |
| Trained on 16 Dec, tested on 17 Dec peak | 77 (3) | 79 | 75 | **87** |
| Trained on 17 Dec peak, tested on 16 Dec | 84 (4) | 86 | 87 | **89** |
| Both peak sessions pooled, leave-one-out (of 180) | 161 (7) | 165 | 162 | **177** |

*Leave-one-out*: each knock is classified by a model trained on the other
knocks of the same session (last row: of both sessions). The two rows "trained
on … tested on …" are the ones that say something about a new session: the
model had seen no knock of the session it was tested on, and the two sessions
were a day apart, knocked by two different persons (B on 16 December, A on
17 December), with different gains on the board.

**The `?` answer.** With the threshold 0.40 on the largest probability:

| Test | Correct | `?` | Wrong |
|---|---|---|---|
| 16 Dec, leave-one-out | 90 | 0 | 0 |
| 17 Dec peak, leave-one-out | 87 | 1 | 2 |
| 17 Dec early RMS, leave-one-out | 85 | 1 | 4 |
| Trained on 16 Dec, tested on 17 Dec peak | 87 | 0 | 3 |
| Trained on 17 Dec peak, tested on 16 Dec | 89 | 1 | 0 |

The threshold does little on these data. With so few training knocks the
probabilities are low also for correct answers, and the wrong answers are not
the least certain ones: at 0.50 the cross-session tests give 86 / 1 / 3 and
88 / 2 / 0, at 0.60 they give 79 / 8 / 3 and 82 / 8 / 0. 0.40 was chosen as
the largest of the values tried (0.4, 0.5, 0.6, 0.7) that costs at most one
correct answer in every test above; it is a default of `train_zones.py`
(`--uncertain-below`), not a tuned value.

### Live on 18 December 2026

Two guided sessions with `host/live/evaluate.py --classifier` on the board
(peak build, the demo configuration), the model trained on the two peak
sessions above (16 and 17 December, 20 knocks per zone). Person A,
fingertip, strength not controlled; 90 knocks each, 10 per zone in shuffled
order. "Board rule" is the board's own answer with its `?`; "classifier" is
the laptop's, with its `?` below 0.40.

| Session | Where the knocks were | Board rule: correct / `?` / wrong | Classifier: correct / `?` / wrong | File |
|---|---|---|---|---|
| A, 13:16 | on the sensor marks | 76 / 12 / 2 (84.4 %) | **87** / 1 / 2 (96.7 %) | `data/live/2026-12-18_131629_eval.json` (not in git) |
| B, 13:21 | spread over the whole cell, up to its borders | **70** / 11 / 9 (77.8 %) | 65 / 5 / 20 (72.2 %) | `data/live/2026-12-18_132111_eval.json` (not in git) |

- **At the marks the classifier is better** (87 against 76), mostly because
  it answers where the board says `?`. This is the first test of the model
  on a session it had not seen, live.
- **Away from the marks it is worse** (65 against 70, and 20 wrong against
  9). It was trained on knocks at the marks only, and what it learnt does
  not carry to the rest of the cell. The board's rule, which needs no
  training, degrades less. A classifier for the whole cell would have to be
  trained on knocks spread over the cells.
- The proposal's target (95 % near cell centres) is met by the classifier in
  session A, by neither in session B; session B is not what the target is
  defined on.

### Limits

- **Two sessions per feature at most.** Two peak sessions on two days, one
  early-RMS session. The cross-session numbers are one pair of sessions, 90
  knocks each; a difference of two or three knocks between rows is within
  what another session could change. There is no cross-session test for the
  early RMS.
- **Trained on zone-centre knocks only.** Every training knock was on a
  sensor mark. Session B of 18 December shows what that costs for knocks
  elsewhere in a cell: see above.
- **A trained method.** It learns this plate with these supports, sensor
  positions and this way of knocking. After a change to any of them it has to
  be trained again, and until then its numbers do not apply. The leave-one-out
  rows are optimistic for that reason: training and test knocks come from the
  same session.
- **Live once.** The numbers of "What was measured" are replays of recorded
  amplitudes; the two sessions of 18 December are the only live ones, one
  person, one day.
- **A knock with a missing sensor** (`nan` or 0 in the `FEAT` line) is not
  classified; the board's answer is used for it. No such knock is in the three
  sessions.
- The 16 December file has no `feature=` in its settings line (firmware
  0.1.0); it is taken as the peak, which is what that firmware computed.
