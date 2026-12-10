# knock_live — Benchmark 1 on the board

Firmware for Benchmark 1 of `Final_Proposal_v2_EN.md` (§4.2–4.4, §5.1): knock on
the plate, and the board says which of the nine zones was hit.

> **Not run on hardware yet.** It builds, and the decision and the line formats
> are unit-tested on a PC. The loop itself has only been read, not run. See
> [First run](#first-run-what-to-look-at).

This is the minimum version for the first demo: accelerometers only. What is
left out is listed [at the end](#not-in-this-version).

## What it does

1. Every 20 ms it reads all nine BMI160s (the same readout as `t07_capture`).
2. When any sensor sees more than **300 mg** of dynamic acceleration (the
   acceleration with gravity taken off), that is a knock.
3. It waits until every sensor has its window: 4 samples before and 16 from the
   trigger on (−10 ms … +37.5 ms at 400 Hz).
4. For each sensor it takes the peak dynamic acceleration A_i in that window and
   multiplies it by that sensor's gain c_i.
5. **zone = the sensor with the largest c_i · A_i.** Zone number = sensor number
   (I0…I8, proposal §2).
6. **Crosstalk guard:** the zone is accepted only if the largest value is at
   least **1.3 ×** the second largest. Otherwise the answer is "uncertain" (`?`).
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
threshold and T7 for the gains; until then the first guesses below are used.

## Lines on the virtual COM port

One text line per item, each ending in `\n`. The exact text is fixed by unit
tests in `firmware/knock-drivers/src/zone.rs`.

```text
# knock_live 0.1.0 thr_mg=300.0 ratio=1.30 gains=1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000
# status sensors=111111111 i2c_errors=0 bus_recoveries=0 reinits=0
HIT:3
FEAT:1,101.2,80.4,512.9,1630.5,498.0,77.3,64.0,95.1,240.6,nan,nan,nan,nan,nan,nan,nan,nan
HIT:?
FEAT:2,90.0,85.5,700.3,812.4,301.9,66.6,nan,70.2,410.0,nan,nan,nan,nan,nan,nan,nan,nan
# knock 3 saturated on I3
```

| Line | Meaning |
|---|---|
| `# knock_live <version> thr_mg=<f> ratio=<f> gains=<c0>,…,<c8>` | The settings in use. `thr_mg` has one decimal, `ratio` two, each gain four. Sent at start-up, before the sensors are set up, and **again every 5 s** while no knock is being collected, so a host program attached late learns the settings within 5 s. |
| `HIT:<zone>` | `0`…`8`, or `?` when no zone was chosen: the guard rejected the knock, or no sensor delivered a window. Sent first, as soon as the decision exists. |
| `FEAT:<n>,<A0>,…,<A8>,<t0>,<t1>,<t2>,<t3>,<P0>,<P1>,<P2>,<P3>` | `n` = knock number, from 1. `A_i` = c_i · A_i in mg with one decimal; `nan` for a sensor that is absent or has no complete window. The eight piezo fields are always `nan` in this version. 17 values after the number. |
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
  against `CSV_LINE_CAP`).
- `#` lines can appear between any two knocks, but never between a knock's
  `HIT` and its `FEAT`.

## Settings

All in `firmware/knock-app/src/config.rs`. Change a value, build, flash. The
first three are checked when the firmware is built (threshold above 0 and at
most 16 000 mg, ratio from 1 to below 10, gains from 0.01 to 100).

| Constant | Value | Set it from |
|---|---|---|
| `TRIGGER_MG` | 300.0 mg | **t06** on the mounted plate: well above the suggested threshold it prints (5 × the median noise) and above what the noisiest sensor needs. Keep it equal to the trigger of t07, so the gains from T7 belong to the same trigger |
| `RATIO` | 1.3 | Tuned on data: `FEAT` lines of knocks at known zones. Proposal §5.1 expects 1.2–1.5. 1.0 switches the guard off |
| `GAINS` | all 1.0 | **T7**: the host's gain-solve prints the line `pub const GAINS: [f32; 9] = [..];` to paste in |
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

The way to make it faster is a shorter `POST`: if the t07 captures show the
peak within the first 20 ms, `POST = 8` saves 20 ms. The gains must then be
measured with the same window.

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

Also not done: the z-axis peak and the window energy of proposal §4.3 (only A_i
is computed), and BMI160 sensor-time stamps.

## First run: what to look at

None of this could be checked without the board.

1. **The log after flashing:** `=== knock_live 0.1.0 ===`, one line per sensor
   (`ready` / `MISSING` / `NOT READY`), `9 of 9 sensors ready`, then
   `ready: knock on the plate`.
2. **The serial port:** the `# knock_live` line right after a reset, then
   `# status sensors=111111111 …`, both again every 5 s.
3. **A knock in each zone:** `HIT:<that zone>`, a `FEAT` line with nine numbers
   and eight `nan`, LED2 flashes. With all gains at 1.0 some zones may come out
   wrong or as `?`; that is what T7 and `RATIO` are for.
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
