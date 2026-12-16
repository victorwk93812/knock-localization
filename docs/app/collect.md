# knock_collect — collection mode

Firmware for the Benchmark 2 dataset (`Final_Proposal_v2_EN.md` §4.4, §7.1):
for every knock it sends the **raw accelerometer window of all nine sensors and
the raw piezo window of all four discs, from the same knock**. Nothing is
computed on the board.

> **Not run on hardware.** It builds; the line formats, the window cutting, the
> time alignment and the trigger's fast path are unit-tested on a PC. The loop
> that runs both acquisitions at once has only been read and budgeted, not run.
> The firmware reports the numbers the budget rests on; see
> [First run](#first-run-what-to-look-at).

**Collect on battery.** The piezo trigger does not reject the 50/60 Hz
interference a laptop charger puts on the inputs (`docs/bench/STATUS.md`, notes
on t09). On a charger the firmware either never arms (`# waiting: …`) or
triggers on the interference.

## Flash and run

From `firmware/`:

```sh
cargo run --release -p knock-app --bin knock_collect
```

The log (defmt over RTT) appears in that terminal; the lines for the recorder
come out of the ST-LINK virtual COM port at **921600 baud, 8N1**. Start the
host recorder first. LED2 on = armed: knock only then.

Wiring: the full array on the plate and the piezo front end on A0…A3. The
array should pass t02 and t04, and the front end t09, before the first run.

## What it does

1. The ADC samples the four piezo inputs continuously (100 kS/s each). While
   armed, the stream is searched for the trigger: a channel more than **60
   counts** from its baseline for **3 samples in a row** (as t09 and t10). The
   last 11 ms are kept in memory all the time.
2. Between two reads of the piezo stream (every 10.24 ms) **one**
   accelerometer's FIFO is read into that sensor's history. The nine sensors
   take turns; each is read about every 92 ms.
3. On a trigger: the piezo window (−1 ms … +10 ms, 1100 frames) is completed.
   50 ms after the trigger all nine FIFOs are read in full, and each sensor's
   window (4 samples before and 16 from the trigger time on, −10 ms … +37.5 ms)
   is cut out of its history.
4. The knock is sent: `K`, 180 `I` rows, 1100 `P` rows, `E`. About 0.4 s.
5. The FIFOs are emptied, the piezo stream is restarted and the baseline taken
   again; when the inputs have been quiet for 50 ms and 300 ms have passed
   since the trigger, the firmware arms and sends `# ready`.

If an accelerometer sees more than **300 mg** while armed and the piezo trigger
does not fire within 5 ms of that sample, the knock is sent all the same, with
`I<k>` as its source and **no piezo rows** (flag `no_piezo`): the piezo samples
of that moment are gone by the time the accelerometer is read. Such a knock
tells that the piezo trigger missed one.

It runs until the board is reset. There is no button handling and it takes no
commands.

## Lines on the virtual COM port

Text lines ending in `\n`. The exact text is fixed by unit tests in
`firmware/knock-drivers/src/collect.rs`.

```text
# knock_collect 0.1.0 thr_counts=60 thr_mg=300.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000
# status sensors=111111111 state=armed knocks=0 i2c_errors=0 bus_recoveries=0 reinits=0 pauses=0 tx_failed=0
# status acq adc_lost=0 adc_overruns=0 fifo_overflows=0 imu_short=0 visits_skipped=0 partial_reads=0 fifo_max=41
# status timing late_us=1612/3950 unread_us=10480/13100 proc_us=1110/1330 visit_us=6890/7420 align_us=1498 copy_us=1004
# ready
K:1,P2,81234
I:0,-4,-10830,12,-31,1002
…
P:-100,1908,1907,1894,1893
…
E:1,180,1100,ok
# ready
```

| Line | Meaning |
|---|---|
| `# knock_collect <version> thr_counts=<u> thr_mg=<f> imu_pre=<u> imu_post=<u> imu_hz=400 piezo_pre=<u> piezo_post=<u> piezo_hz=100000` | The settings. `thr_mg` has one decimal. Sent at start-up, before the sensors are set up, and again every 5 s while no knock is being handled. |
| `# status …` | Three lines after every settings line, see [Status lines](#status-lines). |
| `# ready` | The firmware is armed. Sent every time it arms: once at start-up, after every knock (after its `E` line), and after every pause. |
| `K:<n>,<src>,<t_ms>` | Knock `n` (from 1) begins. `src` = `P0`…`P3` (the piezo channel that fired) or `I0`…`I8` (the accelerometer that saw it, when the piezo trigger did not fire). `t_ms` = MCU time of the trigger in ms since start. |
| `I:<sensor>,<sample>,<t_us>,<x_mg>,<y_mg>,<z_mg>` | One accelerometer sample. `sensor` 0…8; `sample` −4…15, 0 = the sample nearest to the trigger time; `t_us` = the sample's reconstructed time relative to the trigger time in µs (signed); x, y, z in whole mg (rounded), gravity included. 20 rows per sensor, sensors in order. A sensor that is absent or has no complete window has no rows. |
| `P:<sample>,<a0>,<a1>,<a2>,<a3>` | One piezo frame in ADC counts (0…4095). `sample` −100…999; sample 0 is the trigger frame (the first of the 3 samples). 10 µs per frame; channel k is sampled 2.5 µs × k after channel 0. Either all 1100 rows or none. |
| `E:<n>,<imu_rows>,<piezo_rows>,<flags>` | Knock `n` is complete. The row counts are the rows that were sent. `flags`: `ok`, or words joined by `+`, see [Flags](#flags). |
| `# paused <reason>` | The firmware left the armed state without a knock: `adc_lost` (piezo samples were lost), `sensor_init` (a sensor is being set up again, about 42 ms), `bus` (the sensor bus hung and is being recovered). Knocks are not recorded until the next `# ready`. |
| `# waiting: …` | With the settings line, while the firmware has not been able to arm for 3 s: the piezo inputs are not quiet. |
| `# restarted by the watchdog: …` | Once after a reset by the watchdog. |
| `# error …` | The piezo acquisition did not start, or stopped. In the second case the watchdog resets the board. |

Rules the recorder can rely on:

- **Between a knock's `K` and its `E` only that knock's `I` and `P` rows are
  sent.** No settings line, no status line, no other `#` line.
- **`# ready` follows every knock** (after its `E`), once the firmware is armed
  again, and is sent once at start-up when it first arms. If the piezo inputs
  do not become quiet, it does not arm and `# ready` does not come; the
  `# waiting` line says so.
- The `I` rows come before the `P` rows, sensors in ascending order.
- A knock has **1100 piezo rows or none**. None means `no_piezo` (see the
  flags); a recorder that asks for the full window counts such a knock as
  damaged, which is right for the dataset.
- Knock numbers start at 1 after every reset.
- No line is longer than 191 characters plus the `\n` (checked at compile
  time).

### Time alignment

- Piezo: the trigger frame is `P` sample 0. `t_ms` in `K` and the reference of
  `t_us` in the `I` rows are the MCU time of that frame, known to well under
  0.1 ms (the ADC and the MCU's clock run from the same oscillator; the stream
  is anchored when it is restarted).
- Accelerometers: FIFO frames carry no time stamps. The newest frame of a
  readout is taken to have the time at which the FIFO level was read (it is up
  to 2.5 ms older), and the others are spaced 2.5 ms apart. So the windows are
  aligned to the trigger and to each other to about **±1 sample (±2.5 ms)**,
  as in `knock_live` and t07; `t_us` says where sample 0 was placed (within
  ±1250 µs of 0). A module that runs a few percent slow or fast adds up to
  0.1 ms per sample of distance from the newest. Arrival times come from the
  piezos.
- For a knock with source `I<k>` the trigger time is the time of that sensor's
  first sample over 300 mg.

### Flags

Always in this order.

| Word | Meaning |
|---|---|
| `adc_lost` | Piezo samples were lost while armed (the firmware did not read the ADC buffer in time), at some time since the previous `E` line. If that was during this knock's piezo window, `no_piezo` is set as well; otherwise this knock's rows are complete and the flag only says that the firmware was not listening for a moment before it. |
| `fifo_overflow` | An accelerometer FIFO was found full since the previous `E` line (this knock's readout included) and its contents were discarded. |
| `imu_missing` | At least one accelerometer is out of the readout (not answering, or not usable): no rows for it. |
| `imu_short` | At least one accelerometer that is in the readout has no complete window: no rows for it. |
| `imu_clip` | An axis reached 15.5 g in a window that was sent. |
| `no_piezo` | No piezo rows: the knock was triggered by an accelerometer, or piezo samples were lost during the window. |
| `piezo_clip` | A piezo sample is on an ADC rail (0 or 4095). |
| `tx_error` | A line of this knock could not be sent. |

### Status lines

```text
# status sensors=<9 × 0/1> state=<armed|settling> knocks=<n> i2c_errors=<n> bus_recoveries=<n> reinits=<n> pauses=<n> tx_failed=<n>
# status acq adc_lost=<n> adc_overruns=<n> fifo_overflows=<n> imu_short=<n> visits_skipped=<n> partial_reads=<n> fifo_max=<frames>
# status timing late_us=<r>/<e> unread_us=<r>/<e> proc_us=<r>/<e> visit_us=<r>/<e> align_us=<n> copy_us=<n>
```

| Field | Meaning | Expected |
|---|---|---|
| `sensors` | One character per sensor, I0 first: `1` = being read | `111111111` |
| `state` | `armed`, or `settling` (waiting for quiet inputs) | `armed` |
| `pauses` | `# paused` lines so far | 0 |
| `adc_lost` | Times piezo samples were lost while armed or during a window | **0** |
| `adc_overruns` | The same in any state (also while settling) | 0 |
| `fifo_overflows` | Accelerometer FIFOs found full | **0** |
| `imu_short` | Windows that were incomplete, over all knocks | 0 |
| `visits_skipped` | Sensor readings put off because the piezo stream was behind | a few per second at most |
| `partial_reads` | Sensor readings that left frames in the FIFO (it held more than 48) | 0 or rare |
| `fifo_max` | Highest FIFO level seen, in frames (the FIFO holds 170) | about 40 |
| `late_us` | How old the newest piezo sample of a buffer was when the buffer had been read. Largest value since the previous status line / since start | about 1500; **samples are lost at 10 240** |
| `unread_us` | Longest time between two reads of the piezo stream | 10 240 to about 13 000; **far from 20 480** |
| `proc_us` | Time to search one buffer for the trigger and store it | about 1100 |
| `visit_us` | Time of one sensor reading (blocking) | about 6400; at most about 8200 |
| `align_us` | `late_us` of the first read after the stream was last restarted | about 500 + `copy_us` |
| `copy_us` | Time of one read when the data is already there, measured at start-up | about 1000 (an estimate) |

## The timing budget

The sensor bus uses blocking transfers: while one runs, nothing else does. The
ADC's buffer holds 20.48 ms and is read in halves of 10.24 ms. Per half, while
armed and quiet:

| Step | Time | Where the number is from |
|---|---|---|
| Read: the HAL copies 4096 samples out of the ADC buffer | about 1.0 ms | Estimate: 4096 × about 20 cycles at 80 MHz. Measured at start-up (`copy_us`) |
| Trigger and baseline in one pass (`Trigger::scan`) | about 1.0 ms | 56 machine instructions per quiet frame, counted in the disassembly of the release build; taken as 80 cycles × 1024 frames |
| Copy into the window memory | under 0.1 ms | One 8 kB copy |
| One sensor reading: 37 frames + addressing = 232 bytes | about 6.4 ms | 5.2 ms at 400 kHz, times 1.23: t04's rounds (2026-12-05) took 14.4 ms on average where the byte count gives 11.7 ms |
| **Total** | **about 8.5 ms of 10.24 ms** | |

That is 83 % of the processor, 62 % of it in the sensor bus. **The margin is
17 %, on estimates.** The design does not depend on the margin for the piezo
data:

- **The piezo stream comes first.** A sensor is read only when the stream is
  at most 2 ms further behind than it always is; otherwise the reading is put
  off by one half (`visits_skipped`). The FIFOs hold 425 ms against the 92 ms
  between readings.
- **One reading is bounded** at 48 frames (about 8.2 ms). A FIFO that holds
  more keeps the rest for the next reading (`partial_reads`); nothing is lost
  by that.
- With both, the oldest unread piezo sample is at most about 3.5 ms (behind) +
  1.1 ms (processing) + 8.2 ms (reading) = 12.8 ms old when the next read
  starts, against the 20.48 ms the ADC buffer holds. The compile-time check in
  `main.rs` allows the processing 4 ms and the reading 25 % over nominal and
  still asks for a quarter of the buffer to spare.
- If the processor is short all the same, what gives is the accelerometer
  side, and it says so: `visits_skipped` and `fifo_max` grow, then
  `fifo_overflows`, and knocks get `fifo_overflow` and `imu_short`.

After the piezo window is complete (10 ms after the trigger) the ADC is not
needed until the firmware arms again, so the full FIFO readout and the 0.4 s
of lines do not compete with it.

One detail the budget rests on: the HAL wakes the reader only when the ADC
buffer is half full or full. A stream that is restarted just after such a
moment would be read 10 ms late every time. The firmware therefore restarts
the stream 0.5 ms *before* one (it finds the moment by reading one half first)
and checks where it landed; `align_us` shows it, and a restart that landed
more than 2 ms off is done again, up to three times.

## Settings

In `firmware/knock-app/src/collect/config.rs`; each has a comment naming its
source. The accelerometer trigger and window and the fault handling are
`knock_live`'s (`firmware/knock-app/src/config.rs`), used unchanged.

| Constant | Value | From |
|---|---|---|
| `PIEZO_TRIGGER_COUNTS` | 60 counts, 3 samples in a row | t09, t10 |
| `PIEZO_PRE`, `PIEZO_POST` | 100, 1000 frames | t10; proposal §4.2 |
| `TRIGGER_MG` | 300 mg | `knock_live` (t06) |
| `PRE`, `POST` | 4, 16 samples | `knock_live`, t07; proposal §4.2 |
| `REFRACTORY` | 300 ms | `knock_live` (T11) |
| `SETTLE_QUIET_CHUNKS` | 5 (about 50 ms) | as t09 and t10 before each knock |
| `IMU_POST_WAIT` | 50 ms | 16 samples of a sensor 4 % slow + 2 samples of alignment + 3.4 ms |
| `COLLECT_TIMEOUT` | 200 ms | `knock_live`, t07 |
| `IDLE_READ_MAX_FRAMES` | 48 | the budget above; not measured |
| `VISIT_SLACK`, `ALIGN_LEAD`, `ALIGN_TOLERANCE` | 2 ms, 0.5 ms, 2 ms | the budget above; not measured |
| `IMU_GRACE` | 5 ms | not from a test |
| `HISTORY_MIN` | 25 ms | twice the pre-trigger part with its alignment |
| fault handling, watchdog (2 s) | | `knock_live` (t05, t13) |

## When something fails

As in `knock_live` (see `docs/app/benchmark1.md`, "When a sensor fails"): a
missing sensor is left out and probed every 500 ms, a failing one is retried
and then taken out, a stuck bus is recovered, a sensor that answers but sends
nothing for 1 s is set up again, and the watchdog (2 s) resets a hung program.

The difference: setting a sensor up again takes about 42 ms and a stuck
transfer 100 ms, both longer than the ADC buffer holds. So these **pause**
collection: `# paused <reason>`, then `# ready` when the firmware is armed
again. A knock in between is not recorded.

Not handled here: the limits of `knock_live` apply (multiplexer absent at
start-up, a module that switched to SPI, 100 kHz builds but is too slow).

## Not in this version

Features computed on the board, `HIT` / `FEAT` lines, Wi-Fi, table-bump
rejection, a trigger that rejects 50/60 Hz interference, commands from the
host, BMI160 sensor-time stamps.

## First run: what to look at

None of this could be checked without the board. On battery.

1. **The log after flashing:** `=== knock_collect 0.1.0 ===`, one line per
   sensor, `9 of 9 sensors ready`, then `one read of the piezo stream takes
   <n> us; collecting: …`. That `<n>` is `copy_us`: the estimate is 1000. If
   it is above about 2500, the budget does not hold as written.
2. **The serial port without knocking, for a minute:** the settings line and
   the three status lines every 5 s, `# ready` once, LED2 on. Then compare
   with the "Expected" column above. In particular:
   - `adc_lost=0`, `adc_overruns=0`, `fifo_overflows=0`;
   - `late_us` well under 10 240 and `unread_us` well under 20 480;
   - `align_us` about 500 + `copy_us` (a value near 10 000 means the stream
     restart missed, and the log has `piezo stream restart landed … late`);
   - `visit_us` about 6400 and `fifo_max` about 40. If `visits_skipped`
     grows by more than a few per second or `fifo_max` climbs, the
     processor is short: the first thing to try is the sum `copy_us` +
     `proc_us` + `visit_us` against 10 240.
3. **No `K` without a knock.** `K:…,P<k>` without a knock: the piezo trigger
   fires on something (on a charger? spikes three samples wide?). `K:…,I<k>`
   without a knock: 300 mg is too low for that sensor (t06).
4. **A knock:** `K:<n>,P<k>,…` with the nearest disc as `k`, 180 `I` rows,
   1100 `P` rows, `E:<n>,180,1100,ok`, then `# ready` about half a second
   after the knock; LED2 off in between. In the rows: the piezo onset at
   sample 0 of the triggering channel, quiet before it; the accelerometer
   peak within a few samples after sample 0.
5. **Every knock has source `P`.** A knock with source `I` means the piezo
   trigger missed it (too soft for 60 counts) while an accelerometer saw it.
   If that happens with ordinary knocks, the piezo threshold or the 5 ms of
   `IMU_GRACE` need another look.
6. **One knock, one `K`.** Two for one knock: the plate rings longer than the
   re-arm takes (`REFRACTORY`, T11).
7. **Flags other than `ok`** on ordinary knocks, and which: `imu_short` on the
   same sensor every time points at that module's rate or at `IMU_POST_WAIT`.
8. **Unplug a sensor and plug it back in:** its character in `sensors=` goes
   to `0`, knocks get `imu_missing`; on plugging in, `# paused sensor_init`,
   then `# ready`, and its character is `1` again.
9. **Stopping the log terminal (Ctrl-C)** while it runs must not stop it (as
   for `knock_live`; not tried).
