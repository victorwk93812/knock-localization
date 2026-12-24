# knock_collect — collection mode

Firmware for the Benchmark 2 dataset (`Final_Proposal_v2_EN.md` §4.4, §7.1):
for every knock it sends the **raw accelerometer window of all nine sensors and
the raw piezo window of all four discs, from the same knock**. Nothing is
computed on the board.

> **State on 22 December 2026.** The first version ran on the assembled plate
> on 18 December and triggered without a knock; see
> [Why the sensor bus is silent](#why-the-sensor-bus-is-silent-while-armed).
> What replaced it, described here, ran in short check sessions on 21
> December: no trigger from the bus, every accelerometer FIFO read whole, and
> every window in place. The values seen are in
> [STATUS.md](../bench/STATUS.md), "Notes on knock_collect", and below. A full
> session of several hundred knocks has not been recorded yet.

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
2. While it waits, the firmware **does not talk to the accelerometers at
   all**. They keep sampling into their FIFOs, which are full after 357 ms and
   then overwrite their oldest samples: a FIFO always holds its sensor's last
   357 ms.
3. On a trigger: the piezo window (−1 ms … +10 ms, 1100 frames) is completed.
   50 ms after the trigger the nine FIFOs are read, one after the other (about
   0.3 s), and each sensor's window (4 samples before and 16 from the trigger
   time on, −10 ms … +37.5 ms) is cut out of what its FIFO held.
4. The knock is sent: `K`, 180 `I` rows, 1100 `P` rows, `E`. About 0.4 s.
5. Sensors that failed are looked after, the piezo stream is restarted and
   the baseline taken again; when the inputs have been quiet for 50 ms and
   300 ms have passed since the trigger, the firmware arms and sends
   `# ready`: about 0.85 s after the knock. From the restart of the stream to
   the end of the next knock's piezo window there is no transfer on the
   sensor bus.

A knock that the piezo trigger misses is not recorded. (The first version
sent such a knock as `K:<n>,I<k>,…` without piezo rows when an accelerometer
saw more than 300 mg. That needs the accelerometers read while armed, so it
is gone; see below.)

It runs until the board is reset. There is no button handling and it takes no
commands.

## Why the sensor bus is silent while armed

On 18 December 2026 the first version ran on the assembled plate. It read one
accelerometer FIFO every 10 ms while it waited for a knock, and with nobody
at the plate it reported a knock every few seconds. The recorded windows show
why: a piezo channel sits within ±2 counts of its baseline, then for several
milliseconds (the length of one FIFO read at 400 kHz) carries a pattern that
repeats every 3 samples, some tens of counts with single samples of 90 to
190, and is quiet again at once. All four channels show it. t09 and t10, which
run the ADC with no traffic on the bus, were clean on the same plate the same
evening. So traffic on I2C1 disturbs the piezo samples. The cause on the
hardware side is not known (wiring, ground, the bus edges meeting the ADC's
sample time), and the hardware does not change before the final.

Beyond the false triggers this had two more effects: every real knock's piezo
window contained the burst of the FIFO read that happened to run, which
corrupts onset times; and the trigger search took 4 ms per buffer instead of
1 ms, because the bursts push it off its fast path.

The firmware therefore keeps the bus silent from the restart of the piezo
stream (from which the baseline is taken) until the piezo window of the next
knock is complete, and gets the accelerometer samples of the knock out of the
FIFOs afterwards.

### Reading a FIFO that has overflowed

While the firmware waits, the FIFOs overflow. The BMI160 datasheet
(BST-BMI160-DS000-09, §2.5.2.1) says: "In the case of overflows the FIFO will
overwrite the oldest data. A skip frame will be prepended at the next FIFO
readout if the available FIFO space falls below the maximum size frame." So
the newest samples are there. What the datasheet does not say is that the
data left after an overwrite begin on a frame boundary, or what a read
returns that is under way when the next sample arrives and needs room. In
the headerless format the bench tests and `knock_live` use (6 bytes per
sample, nothing else), a slip of one byte would turn every sample into
nonsense, and nothing in the bytes would show it.

`knock_collect` therefore switches each sensor's FIFO to **header mode**
(FIFO_CONFIG_1 = 0x50) after the usual set-up. Every sample then begins with
the byte `0x84`, a skip frame is `0x40` and a count, and reading past the end
gives `0x80`. The firmware checks every frame, takes the newest run of frames
with nothing between them, and finds the frames again after bytes that are no
frame (`resyncs`). A frame costs 7 bytes, and the chip starts to overwrite once less than its
largest frame (21 bytes) is free, so a FIFO holds 143 samples (357 ms)
instead of 170. The skip frame is only available in this mode.

Each sensor is read twice in a row:

1. the FIFO as it is: 1024 bytes when full, 23 ms on the bus. About 11 new
   samples arrive meanwhile. If the chip does something odd when a sample
   arrives during a read of a full FIFO, it does it at the old end of the
   data, which is not needed;
2. at once what arrived meanwhile (about 12 samples). The FIFO has room now,
   so this is an ordinary read, as every bench test does it, and its time
   stamp is the one that counts: the newest sample was taken at most 2.5 ms
   before the FIFO level was read.

If the second read is not frames from its first byte to its last, or the
first ends in bytes that are no frame, the sensor has no rows for that knock
(`imu_short` and `fifo_overflow`), and it is set up again before the firmware
arms, see [When something fails](#when-something-fails). A skip frame at the start of the second
read is accepted and logged: a sample that arrives just as the first read
begins still meets a full FIFO.

### Placing the window, and each sensor's sample period

FIFO frames carry no time stamps. As before, the newest frame of a readout is
taken to have the time at which the FIFO level was read, and the window's
sample 0 is the frame nearest to the trigger time, counted back from there.
What changed is how far back that is. Earlier a FIFO was read every 92 ms and
the trigger sample was 20 to 44 frames before the newest. Now the stamp is
taken when the sensor's turn comes, about 80 ms after the trigger for I0 and
330 ms for I8: 32 to 131 frames.

Over that distance the module's own sample rate matters. The modules on the
bench ran from 2.9 % slow to 1.2 % fast (t05), and 2.9 % of 131 frames is 3.8
frames: with the nominal 2.5 ms the window of I8 could sit 4 samples early or
2 late, and a window that is late has the knock in the 4 samples the host
uses as the sensor's baseline.

So the firmware measures each sensor's period, by counting: a FIFO that was
read to its end at one moment is asked for its level 300 ms later, which
tells how many samples arrived in those 300 ms, to one sample. That is done
once before the firmware first arms (it adds 0.3 s to the start-up) and after
every knock, while the piezo rows go out; the measurements are summed (with
slow forgetting, so the estimate follows the temperature). One measurement is
good to 0.35 % RMS, five to 0.15 %. The windows are placed with that period,
and the `t_us` of a sensor's `I` rows are that period apart. `period_us` in
the status line shows the nine values.

| | First version | Now |
|---|---|---|
| Time stamp of the newest frame | 0 to 2.5 ms late | the same |
| Frames from the stamp back to the trigger | 20 to 44 | 32 (I0) to 131 (I8) |
| Error from a module 2.9 % off, with 2.5 ms | 0.6 to 1.3 samples | 0.9 to 3.8 samples |
| The same with the measured period | not measured | 0.1 to 0.5 samples after one measurement, under 0.2 after five |

The windows are thus aligned to the trigger and to each other to about ±1
sample, as before; the piezos give the arrival times.

## Lines on the virtual COM port

Text lines ending in `\n`. The exact text is fixed by unit tests in
`firmware/knock-drivers/src/collect.rs`.

The version in the settings line tells the two schemes of `knock_collect`
apart. A recording that says 0.2.0 is from 18–21 December 2026: either the
first scheme, which read the accelerometers while it waited (its status lines
have `visits_skipped`), or the first check sessions of the present one (its
status lines have `frames=`). From 0.3.0 on it is always the present scheme.
`knock_live` shares the version number; nothing in it changed with 0.3.0.

```text
# knock_collect 0.3.0 thr_counts=60 thr_mg=300.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000
# status sensors=111111111 state=armed knocks=0 i2c_errors=0 bus_recoveries=0 reinits=0 pauses=0 tx_failed=0
# status acq adc_lost=0 adc_overruns=0 imu_short=0 top_ups=0 rate_rejected=0 period_us=2500,2573,2548,2500,2470,2500,2500,2531,2500
# status fifo broken=0 resyncs=0 skips=27 overreads=0 frames=143,143,143,143,143,143,143,143,143 tail=12,12,13,12,12,12,12,13,12 unusable=000000000
# status timing late_us=1612/3950 unread_us=10480/13100 proc_us=1110/1330 readout_us=268400/271900 align_us=1498 copy_us=1004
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
| `# status …` | Four lines after every settings line, see [Status lines](#status-lines). Free text for the recorder; the fields changed with this version. |
| `# ready` | The firmware is armed. Sent every time it arms: once at start-up, after every knock (after its `E` line), and after every pause. |
| `K:<n>,<src>,<t_ms>` | Knock `n` (from 1) begins. `src` = `P0`…`P3`, the piezo channel that fired. (`I0`…`I8` is still part of the format, for an accelerometer as the source; this version does not send it.) `t_ms` = MCU time of the trigger in ms since start. |
| `I:<sensor>,<sample>,<t_us>,<x_mg>,<y_mg>,<z_mg>` | One accelerometer sample. `sensor` 0…8; `sample` −4…15, 0 = the sample nearest to the trigger time; `t_us` = the sample's reconstructed time relative to the trigger time in µs (signed), the rows of one sensor that sensor's measured period apart (about 2500); x, y, z in whole mg (rounded), gravity included. 20 rows per sensor, sensors in order. A sensor that is absent or has no complete window has no rows. |
| `P:<sample>,<a0>,<a1>,<a2>,<a3>` | One piezo frame in ADC counts (0…4095). `sample` −100…999; sample 0 is the trigger frame (the first of the 3 samples). 10 µs per frame; channel k is sampled 2.5 µs × k after channel 0. Either all 1100 rows or none. |
| `E:<n>,<imu_rows>,<piezo_rows>,<flags>` | Knock `n` is complete. The row counts are the rows that were sent. `flags`: `ok`, or words joined by `+`, see [Flags](#flags). |
| `# paused <reason>` | The firmware left the armed state without a knock: `adc_lost` (piezo samples were lost). Knocks are not recorded until the next `# ready`. (`sensor_init` and `bus` no longer occur: the sensors are only talked to after a knock, when the firmware is not armed anyway.) |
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
- The line formats of `K`, `I`, `P` and `E` and the flag words are those of
  the first version.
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
  to 2.5 ms older), and the others are spaced by that sensor's measured period,
  counted back from it. So the windows are aligned to the trigger and to each
  other to about **±1 sample (±2.5 ms)**, as in `knock_live` and t07; `t_us`
  says where sample 0 was placed (within half a period of 0). See
  [Placing the window](#placing-the-window-and-each-sensors-sample-period).
  Arrival times come from the piezos.

### Flags

Always in this order.

| Word | Meaning |
|---|---|
| `adc_lost` | Piezo samples were lost while armed (the firmware did not read the ADC buffer in time), at some time since the previous `E` line. If that was during this knock's piezo window, `no_piezo` is set as well; otherwise this knock's rows are complete and the flag only says that the firmware was not listening for a moment before it. |
| `fifo_overflow` | The FIFO contents of at least one accelerometer could not be used for this knock: the bytes were not frames where frames had to be, so the samples could not be placed in time (`imu_short` is set as well). The word is from the first version; a full FIFO is now the normal case and is not flagged. |
| `imu_missing` | At least one accelerometer is out of the readout (not answering, or not usable): no rows for it. |
| `imu_short` | At least one accelerometer that is in the readout has no complete window: no rows for it (a transfer to it failed, its FIFO held nothing or not enough, or see `fifo_overflow`). |
| `imu_clip` | An axis reached 15.5 g in a window that was sent. |
| `no_piezo` | No piezo rows: piezo samples were lost during the window. |
| `piezo_clip` | A piezo sample is on an ADC rail (0 or 4095). |
| `tx_error` | A line of this knock could not be sent. |

### Status lines

```text
# status sensors=<9 × 0/1> state=<armed|settling> knocks=<n> i2c_errors=<n> bus_recoveries=<n> reinits=<n> pauses=<n> tx_failed=<n>
# status acq adc_lost=<n> adc_overruns=<n> imu_short=<n> top_ups=<n> rate_rejected=<n> period_us=<9 values>
# status fifo broken=<n> resyncs=<n> skips=<n> overreads=<n> frames=<9 values> tail=<9 values> unusable=<9 × 0/1>
# status timing late_us=<r>/<e> unread_us=<r>/<e> proc_us=<r>/<e> readout_us=<r>/<e> align_us=<n> copy_us=<n>
```

The lists of nine values are per sensor, I0 first. `<r>/<e>` is the largest
value since the previous status line / since start. The recorder stores these
lines as text and does not look into them.

| Field | Meaning | Expected |
|---|---|---|
| `sensors` | One character per sensor, I0 first: `1` = read out after a knock | `111111111` |
| `state` | `armed`, or `settling` (waiting for quiet inputs) | `armed` |
| `pauses` | `# paused` lines so far | 0 |
| `adc_lost` | Times piezo samples were lost while armed or during a window | **0** |
| `adc_overruns` | The same in any state (also while settling) | 0 |
| `imu_short` | Windows that were incomplete, over all knocks | 0 |
| `top_ups` | Extra reads of a sensor whose window was not complete after its readout | 0 |
| `rate_rejected` | Period measurements that were not used (FIFO full, or more than 5 % from 2.5 ms) | 0 |
| `period_us` | The sample period each sensor's window is placed with | 2430 to 2580, steady, the same modules slow and fast as in t05; exactly 2500 for a sensor = not measured |
| `broken` | Sensor readouts that could not be placed in time | **0** |
| `resyncs` | Times a readout held bytes that are no frame, and the frames were found again | 0 (if not: where, see the log) |
| `skips` | Readouts that held a skip frame | 9 per knock (one per sensor, in its first read) |
| `overreads` | Readouts that ended in the over-read marker | 0 |
| `frames` | Frames in the first read of each sensor at the last knock | 143 (a full FIFO); 0 before the first knock |
| `tail` | Frames in the second read | 10 to 13 |
| `unusable` | One character per sensor, I0 first: `1` = the data of its last readout could not be used. It stays `1` after the sensor was set up again until a knock has shown that its data are good. New on 24 December 2026, at the end of the line; older recordings do not have it | `000000000` |
| `late_us` | How old the newest piezo sample of a buffer was when the buffer had been read | about 1700 (2300 on 18 December); **samples are lost at 10 240** |
| `unread_us` | Longest time between two reads of the piezo stream | 10 240 to about 11 000; **far from 20 480** |
| `proc_us` | Time to search one buffer for the trigger and store it | about 1100 (it was 3953 with the bus traffic) |
| `readout_us` | Time to read the FIFOs of all sensors after a knock | about 290 000; the compile-time check allows 9 × 32 500 |
| `align_us` | `late_us` of the first read after the stream was last restarted | about 500 + `copy_us` |
| `copy_us` | Time of one read when the data is already there, measured at start-up | about 1200 (1199 on 18 December) |

## The timing budget

While armed the processor reads the ADC buffer (20.48 ms, in halves of
10.24 ms) and nothing else. Per half:

| Step | Time | Where the number is from |
|---|---|---|
| Read: the HAL copies 4096 samples out of the ADC buffer | about 1.2 ms | `copy_us` = 1199 on 18 December 2026 |
| Trigger and baseline in one pass (`Trigger::scan`) | about 1.0 ms | 56 machine instructions per quiet frame, counted in the disassembly of the release build; taken as 80 cycles × 1024 frames |
| Copy into the window memory | under 0.1 ms | One 8 kB copy |
| **Total** | **about 2.3 ms of 10.24 ms** | |

The first version spent another 6.4 ms of each half in the sensor bus and had
17 % to spare; that budget, and the rules that protected the piezo stream from
the sensor readings (`visits_skipped`, `partial_reads`, `fifo_max`), are gone
with the readings. `proc_us` was 3953 on 18 December because the trigger
search leaves its fast path for every frame with a sample beyond the
threshold, and during a burst most frames had one; on a quiet plate it is
1120 to 1124 µs. In the buffer of a knock it is 2796 µs (median), so about
4.0 ms of 10.24 ms with the copy.

After a knock (times after the trigger; the bus taken as 1.25 times its
nominal speed, t04 measured 1.23):

| Step | Computed until | Measured until |
|---|---|---|
| Piezo window complete | 10 to 21 ms | |
| Wait for the post-trigger samples of the accelerometers | 50 ms | |
| Nine sensors × (1024 + about 84 bytes and addressing): 9 × 32 ms | about 340 ms | about 321 ms (`readout_us` 271 400) |
| `K`, 180 `I` rows, 1100 `P` rows, `E`: about 36 kB at 921600 baud | about 0.73 s | about 0.72 s (33 kB in 396 ms) |
| Restart of the piezo stream (up to 31 ms), 6 quiet buffers, `# ready` | about 0.83 s | about 0.81 s |

Measured: `readout_us` and the recorder's time stamps of the `K`, `E` and
`# ready` lines, medians over five sessions of 23 and 24 December 2026 (1708
knocks); the 50 ms are the firmware's setting. A sensor takes 30 ms: 143
frames, then the 10 to 12 that arrived meanwhile.

The first version was ready after about 0.6 s. Nothing in the 0.8 s competes
with the ADC: the piezo window is complete before the first transfer.

One limit sits in the readout: I8 is read last, 310 ms after the trigger, and
needs its samples from 12.5 ms before the trigger. For a module that runs 4 %
fast that is 337 ms of samples, of the 357 ms its FIFO holds
(with the measured readout and our fastest module, 1.4 % fast: about 308 ms). A compile-time
check in `main.rs` keeps that true for the settings; on the board,
`readout_us` shows the real duration. If the bus is slower than assumed, the
last sensors lose their windows first (`imu_short`).

One detail of the piezo stream: the HAL wakes the reader only when the ADC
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
| `TRIGGER_MG` | 300 mg | `knock_live` (t06); printed in the settings line only, nothing triggers on it |
| `PRE`, `POST` | 4, 16 samples | `knock_live`, t07; proposal §4.2 |
| `REFRACTORY` | 300 ms | `knock_live` (T11) |
| `SETTLE_QUIET_CHUNKS` | 5 (about 50 ms) | as t09 and t10 before each knock |
| `IMU_POST_WAIT` | 50 ms | 16 samples of a sensor 4 % slow + 2 samples of alignment + 3.4 ms |
| `COLLECT_RETRY`, `TOP_UP_LIMIT` | 5 ms, 20 ms | extra reads of a sensor whose window is not complete; not from a test |
| `HISTORY` | 192 samples | a full FIFO (143) and what arrives while it is read |
| `RATE_SPAN` | 300 ms | 120 samples per measurement; under the 351 ms a fast module's FIFO holds |
| `LATE_SLACK`, `ALIGN_LEAD`, `ALIGN_TOLERANCE` | 2 ms, 0.5 ms, 2 ms | not measured |
| `HISTORY_MIN` | 25 ms | twice the pre-trigger part with its alignment |
| `REPAIR_AFTER` | 1 unusable readout | not from a test: a set-up costs less than a lost window |
| `JUNK_LINES`, `JUNK_BYTES` | 4 lines per knock, 16 bytes | log only |
| fault handling, watchdog (2 s) | | `knock_live` (t05, t13) |

## When something fails

The firmware does not talk to the sensors while it waits, so it finds a
sensor that failed when it reads it for the next knock, and repairs it after
that knock has been sent, before it arms again:

- A transfer that fails: that sensor has no rows for the knock (`imu_short`).
  After three failures in a row, or at once if the transfer hung, the sensor
  leaves the readout (`sensors=` shows `0`, knocks get `imu_missing`); a hung
  bus is recovered.
- A sensor outside the readout is probed each time before the firmware arms
  (not more often than every 500 ms) and set up again when it answers.
  **There is no probe while armed.** A sensor that is plugged back in comes
  back with the next knock; until then the status line keeps showing `0`.
- A sensor that answers but whose FIFO was empty at a readout (it has usually
  reset itself after a supply dip) is set up again, at most every 5 s; its
  registers are logged first (`DIAG` line).
- A sensor that answers but whose FIFO data are **not usable** (`broken`,
  flag `fifo_overflow`) is set up again too, after the first such readout and
  at most every 5 s; see [below](#a-sensor-that-delivers-unusable-data).
- Setting a sensor up takes about 42 ms and happens while the firmware is not
  armed anyway, so there is no `# paused` line for it; `# ready` comes that
  much later.
- The watchdog (2 s) resets a hung program; it is fed after every buffer of
  the piezo stream, before each sensor is read or set up, and while a knock
  is sent.

### A sensor that delivers unusable data

On 23 December 2026, between 17:42 and 17:50, sensor I5 went into a state in
which every readout of its FIFO held bytes that are no frame, and stayed in it
for more than 16 hours, until the board was unplugged and flashed again. It
answered on the bus the whole time (`sensors=111111111`, `reinits=0`), so
nothing repaired it, and two sessions have no data from it. `i2c_errors` went
from 0 to 9 in the same period. The likely cause is mechanical: the
border points were being marked on the plate at about that time, which also fits
the knocks counted while no program was running. **That is not proven, and the
bytes are not known:** the firmware did not log them.

Since then the firmware does this:

1. The knock is sent without that sensor's rows, as before. The log shows,
   for each of the two reads, where the first byte is that is no frame, and
   16 bytes from there (at most 4 such lines per knock).
2. Before it arms again it logs the sensor's registers (`DIAG`) and sets the
   sensor up again: soft reset, configuration, FIFO flush, header mode with a
   second flush. According to the datasheet the soft reset puts all settings
   back to their defaults (§2.11.38) and the flush clears all data in the FIFO
   (§2.5.2.5). It does not say what happens to a readout position inside a
   frame, and it is not known whether this clears the state of 23 December.
3. The next knock shows whether it helped: `FIFO data usable again` in the
   log and `0` in `unusable=`. If it did not, the sensor is set up again after
   a later knock, at most every 5 s, and the others are recorded as usual. The
   recorder then says `no data from I<k> in <n> knocks in a row` in red, from
   the third knock on. What is left is to unplug the board.

> **State on 24 December 2026: tested on the board with a provoked fault**
> (the test below, one repair): the first knock had no data from I5, the
> firmware set it up again (`reinits=1`, `broken=2`), and the next two knocks
> had all nine sensors. The normal build then took ten knocks without a
> warning. The fault of 23 December itself has not come back, so whether this
> repair would have cleared it, or only removing the supply does, is not known.

Log lines (the bytes are an example):

```text
WARN  I5: second (or later) read, 81 bytes: not as expected from byte 0 on: [0x13, 0x37, …]
WARN  I5: FIFO readout not usable (Whole after 11 frames, 1 resyncs)
INFO  I5 (mux ch5, 0x68): FIFO data not usable (1 readouts in a row), re-initialising; in the DIAG line FIFO_CONFIG_1 should be 0x50 (header mode)
INFO  I5 (mux ch5, 0x68): DIAG: PMU_STATUS=0x10 (acc normal) … FIFO_CONFIG_1=0x50 (… NOT as written) … => FIFO_CONFIG_1 is not the value written (0x40)
INFO  I5: back in service
INFO  I5: FIFO data usable again after 1 unusable readouts
```

The `DIAG` line knows only the headerless setting, so its "NOT as written" is
normal here; any value other than `0x50` is a finding.

#### Test on the board

Pulling a wire does not provoke this fault: the sensor then stops answering,
which is another path. A test build does it without touching anything. It
leaves one sensor's FIFO in the headerless format at start-up and reads it as
if it had headers, so the bytes really are no frames until the sensor is set
up again. It tests detection, repair and display, not the unknown cause.
From `firmware/`, on battery, with no session running:

```sh
KNOCK_COLLECT_PROVOKE=5 cargo run --release -p knock-app --bin knock_collect
```

and in a second terminal, from `host/`:

```sh
uv run collect/knock_collect.py --port /dev/ttyACM0 --person A --per-point 2 --passes 1 --out ../data/collect-check
```

| # | Do | Expected |
|---|---|---|
| 1 | Read the log | `TEST BUILD: a FIFO fault is provoked on I5; …`, then `TEST BUILD: I5 is left with a headerless FIFO` |
| 2 | Knock once | Recorder: `no data from I5` in red, flags `fifo_overflow+imu_short`. Log: up to two lines `not as expected from byte …`, `FIFO readout not usable`, `re-initialising`, a `DIAG` line (here with `FIFO_CONFIG_1=0x40`, that is the provoked fault), `I5: back in service`. LED2 comes back, a few tenths of a second later than usual |
| 3 | Wait for the status lines (5 s) | `reinits=1`, `broken` 1 or 2, `unusable=000001000` |
| 4 | Knock again | `flags ok`, no `no data` line; log `I5: FIFO data usable again after 1 unusable readouts`; then `unusable=000000000` and `broken` unchanged |
| 5 | Press the black reset button | The same once more, from 1 |
| 6 | **Flash the normal build again** (the command without `KNOCK_COLLECT_PROVOKE`) and knock ten times | No `TEST BUILD` line; `flags ok`; `broken=0`, `reinits=0`, `unusable=000000000`; `# ready` as soon after a knock as before |

Not handled here: the limits of `knock_live` apply (multiplexer absent at
start-up, a module that switched to SPI, 100 kHz builds but is too slow).

## Not in this version

Features computed on the board, `HIT` / `FEAT` lines, Wi-Fi, table-bump
rejection, a trigger that rejects 50/60 Hz interference, commands from the
host, BMI160 sensor-time stamps, a knock from the accelerometers alone, a
probe of missing sensors while armed.

## First run: what to look at

What to check after a change to this program; in the check sessions
of 21 December 2026, 3 and 5 to 7 were as described ("seen" gives values). On battery. Keep the RTT log
(the terminal of `cargo run`) and the serial port both.

1. **The log after flashing:** `=== knock_collect 0.3.0 ===`, `I2C1 at 400000
   Hz, silent while armed; …`, one line per sensor, `9 of 9 sensors ready`,
   then `one read of the piezo stream takes <n> us; measuring the sensors'
   sample periods (0.3 s), then collecting: …`. No `header mode not set` and
   no `period measurement not used` line.
2. **No knock, for a few minutes: no `K` line.** This is what the change is
   for. On the serial port: the settings line and four status lines every
   5 s, `# ready` once, LED2 on. If `K:…,P<k>` still comes without a knock,
   look at that knock's `P` rows: a burst that repeats every 3 samples would
   mean bus traffic after all (there should be none); 50/60 Hz means a
   charger. A `K` that comes every 5 s, right after the status lines, would
   point at the serial port: those lines are still sent while armed.
3. **The first status lines, before any knock:** `state=armed`,
   `adc_lost=0`, `adc_overruns=0`; `period_us` with nine values between 2430
   and 2600 (seen: 2469 to 2589) that are **not all 2500** (2500 exactly = that sensor's
   measurement before arming was rejected, `rate_rejected` counts it) and
   that agree with t05's rates for the same modules (period = 1 000 000 /
   rate); `proc_us` about 1100 and `late_us` about 1700, both far below the
   3953 and 6540 of 18 December.
4. **A knock:** `K:<n>,P<k>,…` with the nearest disc as `k`, 180 `I` rows,
   1100 `P` rows, `E:<n>,180,1100,ok`, then `# ready` about 0.85 s after the
   knock; LED2 off in between. The log line of the knock says how long the
   accelerometers took (`accelerometers read in <n> ms`, about 290).
5. **The status lines after it, which decide whether reading an overflowed
   FIFO works as the datasheet says:**
   - `frames=143,…` for all nine: a full FIFO in header mode. A much smaller number means frames were dropped in front of the
     run (a skip frame or a resync in the middle), or the FIFO was not full.
   - `skips` grows by 9 per knock: every first read began with a skip frame.
     If it stays 0 the chip does not send skip frames as described; that
     alone does no harm. If it grows by more than 9, a second read had one
     too (the log has `skip frame (… frames) in a read after the first`);
     note how often.
   - `resyncs=0`, `broken=0`, `overreads=0`. `resyncs` above 0 with
     `broken=0` means the start of a readout was damaged and the frames were
     found again: the design allows for that, but note it. `broken` above 0
     costs windows; the log says for which sensor and how the read ended.
   - `tail=` 10 to 13 everywhere: the frames that arrived during the first
     read. 0 would mean the second read found nothing.
   - `readout_us` about 290 000 (seen: 271 400). Above about 330 000 the last sensors come
     close to the limit of their FIFOs.
   - `imu_short=0`, `top_ups=0`.
6. **The `I` rows of a knock, all nine sensors:** quiet in samples −4 … −1,
   the knock's first movement at sample 1 or 2 (seen in 148 of 162 windows
   of 18 knocks; the others at 0 or 3), at about the same sample on every
   sensor. The sensor's filter delays the movement after the piezo trigger.
   A sensor whose first movement sits before 0 or at +4 is misplaced: compare its `period_us` with t05,
   and whether it is always the same sensor and always a late one (I6 … I8
   are counted back furthest). This is the check of the window placement;
   nothing else shows it.
7. **Ten knocks, then `period_us` again:** the values should have moved by
   less than about 20 (seen: up to 15) from those before the first knock and stay there.
8. **The `P` rows of a knock:** quiet before sample 0, no burst pattern
   anywhere in the 11 ms (the bus is silent until the window is complete).
9. **One knock, one `K`.** Two for one knock: the plate rings longer than the
   re-arm takes (`REFRACTORY`, T11).
10. **Soft knocks:** a knock that gives no `K` at all was below the piezo
    threshold. There is no second trigger any more; if ordinary knocks are
    missed, the threshold of 60 counts needs another look.
11. **Unplug a sensor, knock, plug it back in, knock twice:** the first knock
    has `imu_short`, then (after three failures, or at once if the bus hung)
    `imu_missing` and `0` in `sensors=`; after plugging in, the next knock
    still lacks it, and from the one after it is back (`1`, and `reinits`
    one higher).
12. **Stopping the log terminal (Ctrl-C)** while it runs must not stop it (as
    for `knock_live`; not tried).
