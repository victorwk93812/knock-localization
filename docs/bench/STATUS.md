# Status and known limits of the bench tests

Read this before trusting a number. Update it as tests are run on the board.

**As of 2026-12-10:** t00 to t06 and t09 have run on hardware, on the
breadboard, before the plate is assembled; the logs and their status are in
[results/README.md](results/README.md). Not yet run on hardware: t07, t10, t13,
and the tests without a binary (T8, T11, T12, T14).

**Added 2026-12-17:** t07 has since run on the assembled plate, as T7, on
16 December 2026; see the first note below. The list above is otherwise as it
was on 10 December.

**Added 2026-12-21:** t10 ran on the assembled plate on 18 December 2026
(notes on t10). `knock_collect` ran on the plate: its first version on 18
December, which triggered without a knock, and the present version (sensor
bus silent while armed) in two short check sessions on 21 December; see
[Notes on knock_collect](#notes-on-knock_collect). T11 (the long window of
t10), t13 and the tests without a binary have still not run.

## Notes on t07 (knock capture)

- **T7 of 16 December 2026 did not meet its criterion, and its gains are not a
  calibration.** Runs of 20 knocks, 2 cm beside each sensor and on the
  centre mark. Centre knocks after calibration: I2/I6 = 1.246 and a corner
  spread of 38.7 % (asked: less than 10 %); the knock-to-knock CV was
  up to 29.3 %. `knock_live` nevertheless runs with those gains by default,
  with I3 and I4 adjusted by hand (solver: 0.713 and 0.954; in the firmware:
  0.980 and 1.005), because that is the configuration that was evaluated on
  the board (93.3 % of 90 knocks, with I4 = 0.954) and that the demo uses.
- **Why the gains are not used with the early RMS.** The recordings of that
  T7 show that on this plate the whole-window peak is a poor measure of
  nearness: the largest peak is on the knocked sensor in 167 of 220 knocks,
  because after about 10 ms the whole plate rings. The RMS over the first 4
  samples names it in 216. Gains solved from whole-window peaks even out the
  ringing, not the sensors, and they do not apply to another feature; the
  early RMS therefore runs with all gains at 1.0 (`GAINS_EARLY_RMS`). Numbers,
  and what is not verified: [`docs/app/benchmark1.md`](../app/benchmark1.md),
  "The zone feature". On the board on 17 December 2026 the early RMS showed
  no clear advantage (78 correct, 8 uncertain, 4 wrong of 90, against 77, 3
  and 10 for the peak); the peak stays the default.

- **Start the capture script before starting the test.** That is the reliable
  order: every knock ends up in the file. The firmware sends the column header
  (`# t07_capture,knock,sensor,...`) at start-up and again before every knock,
  so a script attached later still records the knocks that follow. It misses
  the knocks before it, and the one being sent while it attached.
- **The file is complete only after the blue button is pressed.** That sends
  `# end`. Without it the script still analyses the run and says so, and it drops
  a knock that was cut off.
- **A missing sensor has no sample rows and the peak `nan`** in the
  `# knock <n> peaks` line. The script treats such a sensor as absent, not as a
  zero reading. Files from the first firmware version have `0` there instead;
  the script still reads them and takes a `0` without sample rows as absent.
- **Trigger: 300 mg** of dynamic acceleration on any sensor; a first guess, to be
  set from the t06 noise numbers.
- **Window:** 4 samples before the trigger and 16 from it on (−10 ms …
  +37.5 ms at 400 Hz). The windows of different sensors are aligned to about ±1 sample
  (±2.5 ms), because the sensors' FIFO data carries no timestamps. That is fine
  for peak amplitudes and useless for arrival times; arrival times come from the
  piezos (t10).
- **At least 300 ms between knocks.** Faster knocks are merged.

## Notes on t09 (piezo front end)

- **2026-12-16, on the assembled plate** (log
  `results/2026-12-16_111424_t09_glued.log`): the one-sample spikes are
  there on the plate too, fewer and larger than on the breadboard: 232, 221
  and 227 per second on A0, A1 and A3, the largest 67, 83 and 90 counts; A2
  had 2 in 5 s. No trigger in the 11 s before the first knock. In that log
  A2 already rests at 1800.5 counts, 94 below the others, and passes: the
  signature of the loose jumper wire found by t10 on 18 December (notes on
  t10). **t09's idle checks did not find that loose wire** (mean, RMS and
  response all passed); t10 did (the disc was never first). t09 alone does
  not clear an input.

- **2026-12-10: the piezo inputs carry one-sample spikes; the trigger now asks
  for three samples in a row.** Changed in the firmware and tested on the
  host; **not yet run on hardware.**
  - What happened: t09 on battery (log `results/2026-12-10_212039_t09.log`).
    Phase 1 passed on all four channels (mean 1907.4, 1907.6, 1893.2, 1892.4
    counts; RMS 2.87, 2.83, 0.99, 2.64). Phase 2 reported 94 "knocks" in 64 s,
    one every 0.5–0.6 s, which is as fast as the firmware re-arms. Almost none
    was a knock, and real knocks were lost while the false windows were sent.
  - What the recording shows: A0, A1 and A3 carry spikes **exactly one sample
    wide** (10 µs), of both polarities, about 500 per second per channel, up
    to about 64 counts. On A0, 488 of 492 spikes of 15 counts or more are one
    sample wide. The sample after a spike is back at the noise level (1.7
    counts on average, against 1.0 typical): no decay tail. A2 has few and
    small ones (about 40 per second, up to about 18 counts). The idle RMS
    stays low (2.6–2.9 counts; A2 1.0) because the spikes are rare, so the
    RMS check does not see them. The idle min and max do: 1843 and 1972 on A0
    (−64, +65).
  - They were already there on 9 December on battery, a little smaller: idle
    min/max 1859/1963 on A0 (−49, +55) in `results/2026-12-09_164852_t09.log`.
    They have grown to about ±64 and now cross the trigger threshold of 60
    counts. The 9 December statement "on battery: no false triggers" was true
    for that size.
  - **The source is not known.** Ruled out: signal from the discs. The input
    network is 10 kΩ in series and 1 nF to ground at the pin (time constant
    10 µs); a voltage on the disc side cannot rise and vanish within one
    sample through it, and a spike of 60 counts at the pin would leave about
    22 counts on the next sample. So the spikes enter after the filter: the
    wire to the pin, the ADC, or its supply. Not looked into yet.
  - The fix: the trigger fires when a channel has been more than 60 counts
    from its baseline, on the same side, for **3 consecutive samples**
    (30 µs). The trigger time is the first of the three, so t10's timing does
    not move. A real knock stays beyond the threshold for many samples. The
    same rule is used for settling before a knock, for "channel responded" in
    t09 and for the onset in t10 (firmware and `capture.py`); spikes are left
    out of the baseline tracking and of the onset's noise estimate; the long
    window of T11 takes a 3-point median before its peak hold.
  - Replay of the recording through the new trigger on the host (per window,
    baseline from its first 50 rows): **3 of the 94 windows still fire.** Two
    are a weak, slow, real signal on A3 (peak about 80 counts, beyond the
    threshold for up to 0.5 ms; they fire on the same sample as before). The
    third was captured on a spike on A0 and holds a real signal on A1 4.5 ms
    later, which is where it now fires.
  - **Reported values stay raw.** Idle min, max and RMS, and the min, max and
    peak of a knock, are taken from every sample, so on a quiet channel they
    can be a spike (up to about 64 counts). t09 writes `no response` on the
    line of a channel that never stayed beyond the threshold for 3 samples.
  - t09 phase 1 now counts the spikes per channel (samples more than 15
    counts from the mean whose two neighbours are not) and prints the count
    and the largest. No pass or fail: it is the number to follow when the
    wiring changes. Expected from this recording (counted with the same rule
    over its complete windows, 0.7 s in all): 400–500 per second on A0, A1
    and A3, a few tens per second on A2, the largest about 65 counts.
  - Limits of the rule: a signal that changes side faster than every three
    samples (above about 17 kHz) cannot fire the trigger; the input filter's
    corner is 16 kHz. A disturbance three or more samples wide on one side
    would still fire it; none in this recording did. A signal that hovers
    right at the threshold fires a few samples later than before, when it
    first stays beyond it for three samples. The 60 Hz interference with the
    charger (below) is a slow signal and is **not** removed by this.

- **2026-12-16: the onset search of t10 starts 0.5 ms before the trigger.**
  Changed in the firmware and in `capture.py`, tested on the host; **not yet
  run on hardware.**
  - The flaw: the trigger fires at 60 counts, the onset rule at max(8 σ, 6
    counts). On the disc that triggers, the onset is therefore before the
    trigger. The search began at the trigger entry, so that onset could not
    be earlier than 0, and the knock's first samples were part of σ. Both
    errors fall on the nearest disc only: every arrival-time difference
    (T10, method 2c of Benchmark 2) was too small.
  - The fix: the last 50 samples (0.5 ms) before the trigger are a guard
    (`ONSET_GUARD` in `knock_drivers::piezo`, `ONSET_GUARD_SAMPLES` in
    `capture.py`). Mean and σ come from the 50 samples before it, the search
    starts where they end. The first channel's onset is now normally
    negative. The CSV columns and the `onsets_us` line are unchanged. T11
    (long window) is not affected: its ring-down is counted from the trigger
    and uses the trigger's tracked baseline, not the pre-trigger entries.
  - Where the 50 comes from: the seven t09 recordings of 10 December (taps on
    the discs on the bench; 216 complete windows, 60 that fire the present
    trigger). In the 35 quiet windows that fire at the trigger row the onset
    of the firing channel lies 0.8 to 27.7 samples before the trigger (median
    3.0, 90 % within 16, the 22 hard taps within 17.4); the longest of all is
    38.9 samples, a weak signal (peak 107 counts). With the old rule the same
    35 onsets were later by 2.4 samples in the median, by 10 samples (100 µs)
    or more in 6, and 3 had no onset at all.
  - **Not known:** the rise time of knocks on the assembled plate, above all
    centre knocks (13.9 cm to every disc). A signal that needs more than
    0.5 ms from 6 to 60 counts is in the baseline again and its onset comes
    out late or missing; the weak, slow signal in
    `firmware/knock-drivers/testdata/t09_knock.csv` is one. If the first t10
    files show that, the guard and the 1 ms before the trigger (`PRE`) have
    to grow together, for example to 1 ms and 2 ms.
  - One guard on the host: `collect/kc_checks.py` (had 20 samples) and
    `locate/features.py` (had 30) now take it from `capture.py`.

- **2026-12-09: bias values changed after the first runs on hardware.** Bias
  resistor per channel 1 MΩ → **100 kΩ**; VMID divider 100 kΩ + 100 kΩ →
  **10 kΩ + 10 kΩ**. The ADC, sampling each channel 100 000 times a second,
  loads the input like a resistor of 1.7–2 MΩ to ground (1 / (f × C) with
  C = 5–6 pF, fitted to the measurements: 4.9 pF fits the first network,
  5.9 pF the present one; the [t09](tests/t09_piezo_dc.md) page has the
  model). With 1 MΩ the inputs idled at 1048,
  1050, 1010, 1032 mV (about 1300 counts, FAIL); t00, which converts only a
  few times, read 1594–1601 mV on the same wiring. With the new values: idle
  mean 1908.1, 1908.4, 1894.3, 1893.2 counts (1538, 1538, 1526, 1525 mV), RMS
  2.3–2.6 counts. The idle limit is now **1900 ± 150 counts**.
  - t09 idle checks pass on hardware with the new values except the old limit
    (A2 and A3 were 4 counts below 2048 − 150); knock response seen on all four
    channels; hard direct knocks reach the ADC limits as expected. With the
    new limit, on battery, all idle checks pass (log
    `results/2026-12-09_163206_t09.log`): mean 1908.2, 1908.5, 1894.3, 1893.3
    counts, RMS 2.47, 2.48, 1.03, 2.43.
  - Side effects: high-pass corner with a 10–30 nF disc about 53–160 Hz (was
    5–16 Hz); the divider draws 165 µA (was 16.5 µA).
  - **Run t09 on battery for now.** A laptop charger puts 60 Hz interference
    on all four channels. With the old 1 MΩ: about 56 counts peak-to-peak,
    idle RMS 14. With the new values and the charger connected: idle mean
    unchanged (1908.2, 1908.4, 1894.3, 1893.1 counts); idle RMS 6.13, 5.63,
    8.74, 5.24 counts (A2 fails the limit of 8); the pre-trigger level hops
    between about 1897 and 1920 counts (about ±11, was ±28); the trigger (60
    counts) fires without any knock, about 22 times in roughly 60 s, mostly on
    A2, with peak deviations of 50–80 counts. On battery with the same values:
    RMS 2.3–2.6 counts and no false triggers.
  - **Open: a trigger that ignores 60 Hz interference.** The acquisition
    firmware and t10 will need one, for example a threshold scaled from the
    idle noise, or triggering on the deviation from a short running mean. Not
    decided yet, not implemented.
  - The piezo leads on the brass side are yellow, not black.
  - `capture.py` merged two firmware runs when the board was restarted while it
    listened (`knock 1: 2200 rows`). It now starts a new file when the knock
    numbers start again.

- **Sampling is 100 000 samples/s per channel, exactly**, derived from the ADC
  clock (80 MHz ÷ 8, 25 clock cycles per conversion, 4 channels). The register
  setting for the ÷ 8 is from memory of ST's reference manual and is not modelled
  by the HAL. **t09 measures the delivered rate and fails if it is off by more
  than 1 %**, so a wrong setting cannot go unnoticed.
- **A hard knock reaches the ADC limits (0 or 4095) by design.** The diode clamps
  act at about −0.65 V and 3.95 V, just outside the ADC's 0–3.3 V range, so the
  ADC saturates before the clamps do. t09 reports this as a warning, not a
  failure. A flat top below the rails would mean something else is limiting.
- **Check the pin voltage limit before connecting A0–A3.** 3.95 V on a 3.3 V pin
  has to be within the STM32L475 datasheet's absolute maximum ratings (input
  voltage and injected current for analog pins). Not yet checked: the datasheet
  is not in `references/`.
- **Thresholds:** idle level 1900 ± 150 counts (set from the log of
  9 December, see above). First guesses: idle noise below 8 counts RMS, knock trigger 60 counts from the baseline
  for 3 samples in a row (see the note of 10 December above), flat-top = 5
  consecutive samples within 3 counts of the extreme. They will be set from the
  first real log.
- **Knocks during the data dump are ignored.** Each knock takes about 0.4 s to
  send (LED2 is off meanwhile). Wait for LED2 before the next knock.
- **The channels are sampled 2.5 µs apart**, one after the other. t10 corrects
  its onset times for this; raw CSV rows are not corrected.

## Notes on t10 (arrival times)

- **2026-12-18: first runs on the assembled plate.** The CSV files are in
  `data/bench/` (not in git); the numbers below are from
  `uv run bench/capture.py --replay <file> --known-pos=-8,4`.
  - The first three runs (`…-134044`, `…-134157`, `…-134557`) showed
    channel 2 faulty: P2 was first in none of 32 knocks and last in 29; it
    rested at 1802–1813 counts against 1893–1920 on the others (mean of the
    samples before −500 µs), with small rectangular steps. Cause: a loose
    jumper wire on that input. After it was reconnected P2 rested at
    1897–1915 like the others. t09 had passed on it (see the note of 16
    December under t09).
  - After the wire was reconnected, ten knocks at (−8, 4) cm (file
    `t10_piezo_time-20261218-140313.csv`): P2 first in 8 of 10, wave speed
    187–631 m/s (median 375 m/s), fit residuals 26–169 µs.
  - In the evening, ten knocks at the same point
    (`t10_piezo_time-20261218-222655.csv`): P2 first and P3 second in 10 of
    10, 278–380 m/s (median 334 m/s), residuals 24–99 µs. The first
    channel's onsets lay 54 to 86 µs before the trigger, far from the guard
    at −500 µs.
  - Hard knocks reach the ADC limits on the near discs, as t09 showed.
  - T11 (the long window, ring-down) has not been run; `REFRACTORY` stays
    at 300 ms.

- **2026-12-10: sensors and discs renumbered**, before anything was glued
  (proposal §2). The positions did not move. I0 is now the middle of the row
  nearest the breadboard, (0, −6.67), and I1 to I7 follow counter-clockwise
  seen from above; P0 is at (+13, −5) and P2 at (−13, +5), P1 and P3 stay.
  I*k* is still on multiplexer channel *k* and P*k* on A*k*, so every log
  taken on the breadboard stays valid: there a number means a channel, not a
  place. Reason: the numbers follow the order of the multiplexer's channel
  pins and of A0–A3 as seen from the breadboard, so the bundles do not cross.
  `capture.py` (disc positions, the corners I1, I3, I5, I7 and the pairs
  I0/I4 and I2/I6 of the symmetry check), the host display and the test data
  follow. The firmware holds no positions. Not run on hardware.
- **2026-12-10: the piezo discs moved to (±13, ±5) cm**, before anything was
  glued (proposal §2 and §6). `capture.py` (the wave-speed fit), the synthetic
  test data and the [t10](tests/t10_piezo_time.md) page use the new positions.
  The firmware does not use the positions. Not run on hardware.
- **The expected time differences on the t10 page are computed** from the
  theoretical group speed for 2–8 kHz, not measured.
- **The window starts 1 ms before the trigger.** The center is now 13.9 cm
  from every disc. If a weak, spread-out wave front needs more than 1 ms to
  grow from the onset level to the trigger level (60 counts), the onset lies
  before the window; if it needs more than 0.5 ms, it lies before the onset
  guard (see the note of 2026-12-16 under t09) and comes out late. Not seen
  yet, because not run; the t10 page says what it would look like.

## Notes on the sensor bus (I2C1)

- **Seen once on the assembled plate: only two of the nine sensors found at
  a start-up.** One press of the black reset button cured it; the date and
  the program are not recorded, and the cause is not known (the
  multiplexer's RESET pin is not wired, see "Known limits"). The
  troubleshooting table of `docs/app/benchmark2-guide.md` has the steps.

- **Changed after the first run of t01 on the board.** The sensor bus now uses
  blocking transfers (no DMA, no interrupts) and takes its clock from the 16 MHz
  oscillator directly. t01 to t06 have run with this since (t03: 10⁶
  transfers without an error, `results/2026-12-05_131714_t03.log`).
- **Why the clock:** at 80 MHz the HAL computes two bus timing values that are too
  large for their register fields. They are cut down without a warning, which
  leaves 100 ns of data set-up time: the 400 kHz minimum with no margin, on 30 cm
  wires. At 16 MHz the values fit (500 ns).
- **Blocking transfers stay for now.** Whether the clock change alone would have
  been enough is not known; DMA transfers on this bus have not been retried.
- **Effect on the tests:** nothing else runs during a transfer. A stuck bus ends
  as a timeout, so no test can hang on it.
- **A stuck bus now triggers bus recovery.** Before, the timeout was counted as an
  ordinary error: the round went on, every sensor cost 250 ms (2.25 s for nine,
  more than t13's 2 s watchdog) and the bus was never recovered. Now the round
  stops at the first timeout, the bus is recovered, and t05 and t13 treat that
  sensor as disconnected. **Seen on the board once, unplanned,** in t05 on
  2026-12-09 (`results/2026-12-09_164726_t05_verbose.log`): under hard knocks
  a transfer to I3 timed out with SDA and SCL both low; the round stopped,
  the recovery ran (`bus recovery 1`; it reported SDA still low after its
  nine clock pulses), I3 was left out and set up again 2.35 s later, and the
  other sensors were read normally in the meantime. Not yet tried on
  purpose (see "To try it" below), and not in t13.
- **Time limit per transfer: 100 ms at 400 kHz, 250 ms at 100 kHz.** The longest
  transfer (a full sensor buffer) takes about 28 ms and 97 ms. One stuck transfer
  costs the other sensors one time limit, well inside their 425 ms buffers.
- **Changed log text:** t00, t01 and t02 print a stuck bus as `I2C error Timeout`
  (before: `I2c(Timeout)`). In the other tests it shows as `Bus(Timeout)` or
  `Mux(Timeout)` and in the `timeout` column, followed by a `bus recovery` line.
- **t04, t06 and t07 stop after 20 bus recoveries** ("run abandoned"). A wire that
  stays shorted ends these tests after a few seconds instead of slowing them down.
- **To try it:** during t13, connect one sensor's SDA to GND for a few seconds.
  Expected: `I<k> stopped answering (Bus(Timeout))` or `(Mux(Timeout))`, then
  `bus hung; recovery 1: ...`. While the wire is in place the other sensors may
  be reported down as well; all must come back after it is removed. No
  `reset by watchdog`.
- **The onboard sensor bus (I2C2) has the same clock change**, for the same
  reason. It still uses DMA transfers. It passed t00 before the change; t00 has
  not been re-run since.

## Notes on knock_collect

`knock_collect` is the firmware of the Benchmark 2 dataset
([`docs/app/collect.md`](../app/collect.md)). The session directories named
here are in `data/` and not in git.

- **2026-12-18, first version, on the plate: knocks without a knock.** It
  read one accelerometer FIFO every 10 ms while it waited, and it reported a
  knock every few seconds without one being made, mostly from P2. An idle
  session of the recorder (`data/collect/20261218-223500_idle`, 82 s, nobody
  knocking: 17 knocks, 15 from P2 and 2 from P3) shows why: during every accelerometer read all four piezo channels carry
  a burst, a pattern that repeats every 3 samples with single samples 90 to
  190 counts off; between the reads they stay within ±2 counts of their
  baseline. Its status lines: `proc_us` about 4000 (3995 to 4119; the design
  assumed 1100), `late_us` up to 6657, `visits_skipped` 1216,
  `partial_reads` 2855, `fifo_max` up to 166, and one lost ADC buffer
  (`adc_lost=1`, `pauses=1`). t09 and t10, which run the ADC with no traffic
  on the sensor bus, were clean on the same plate the same evening. **How the
  bus traffic reaches the piezo inputs has not been measured** (wiring,
  ground, the bus edges meeting the ADC's sample time); the hardware does not
  change before the final.
- **Fixed by pull request #49:** no transfer on the sensor bus from the
  restart of the piezo stream until the piezo window of the next knock is
  complete; the accelerometer windows are read from the overflowed FIFOs
  after it, in header mode. The accelerometer-only knock (source `I<k>`) is
  gone with it. Reasoning and budget: `collect.md`, "Why the sensor bus is
  silent while armed".
- **2026-12-21, present version, first runs.** It was flashed during a check
  session; after that, P2 was quiet (observed at the plate). Two short check
  sessions with the recorder, `data/collect-check/20261221-183229_main` and
  `…-223157_main` (2 and 6 accepted knocks, flags `ok` and `piezo_clip`),
  about four hours apart with the board running in between. No knock was
  recorded that nobody made; in the second session the first 31 s, without a
  knock, gave no `K` line. What the status lines showed:
  - `copy_us` 1198; `proc_us` 1120 to 1124 while waiting (up to 2796 in a
    5 s period that held a knock); `late_us` up to 2617; `unread_us` up to
    11 119; `align_us` 1681 to 2617. All far from the limits (10 240 and
    20 480).
  - `readout_us` 271 056 to 271 444; `imu_short=0`, `top_ups=0`,
    `rate_rejected=0`.
  - `skips` 9 per knock; `resyncs=0`, `broken=0`, `overreads=0`; `tail` 10
    to 12.
  - **`frames=143` on all nine sensors at every knock, not the 146** the
    design first assumed. It fits the datasheet (§2.5.2.1): overwriting
    starts when the free space falls below the largest frame, which in header
    mode is 21 bytes (header, magnetometer, gyroscope, accelerometer), and
    (1024 − 21) / 7 is 143. A full FIFO holds 143 samples (357 ms). The
    firmware's constants count with that since 22 December; before, its check
    for a full FIFO during a period measurement (1010 bytes, now 982) could
    never apply. No measurement was wrong because of it that we know of
    (`rate_rejected=0`). The last sensor still has its window.
  - `period_us` before the first knock (one measurement) 2479 to 2589; after
    ten knocks 2472 to 2575. Changes of up to 15 µs.
  - Window placement, from the 18 knocks of the sessions of 21 December with
    a clear accelerometer signal (`…-183229_main`, `…-223157_main`,
    `…-224226_main`, `…-224312_main`): the first movement (5 % of the
    sensor's peak) is at sample 1 or 2 in 148 of 162 windows, at 0 in one and
    at 3 in 13; the sensors' means lie between 1.3 and 2.0.
  - **Not explained:** in a few recorded events all four piezo inputs shift
    together, by 50 to 200 counts (once 600 on P3), for the whole window
    while the accelerometers show nothing. Nothing rejects them yet; undo
    them with `U`.
  - `adc_lost=1`, `adc_overruns=1`, `pauses=1` at some moment in the four
    hours between the sessions; not during a session.
  - `# ready` about 0.48 s after each `K` line (the `K` line is sent after
    the readout).

  The board was not power-cycled in between (`t_ms` 14.4 million, four
  hours, at the second session), so whether it starts `knock_collect` by
  itself after a power-up is still to be seen
  ([benchmark2-guide.md](../app/benchmark2-guide.md), section 2.3).

## Reading a DIAG line

Since the first bench run, every test that sets up the sensors reads each
sensor's settings back and checks that its data buffer fills. Start-up takes
about 0.2 s longer.

- **`MISSING`:** the sensor does not answer, or is not a BMI160.
- **`NOT READY`:** it answers, but a check failed. A `DIAG` line comes with it.
- **`DIAG`:** one line with the sensor's register values, each followed by its
  meaning. Anything unexpected is in capitals. The text after `=>` is the
  conclusion:

| Conclusion | What it points to |
|---|---|
| chip is back at its reset values | The module lost power or was reset after set-up: its supply wire or connector |
| accelerometer is not in normal mode | The mode command was not accepted |
| FIFO enable bit did not stick / a register is not the value written | The chip does not accept the setting: a faulty or non-genuine part |
| the chip reports an error in ERR_REG | The chip rejects the configuration |
| accelerometer produces no data | The sensing part is not running |
| FIFO_LENGTH reads 0 although the FIFO is enabled and the accelerometer has data | The buffer itself does not work: replace the module |
| registers are as configured and the FIFO holds data now | Nothing wrong at this moment: an intermittent fault |

Paste the whole line when reporting a fault. The full bit-by-bit table is in
`firmware/README.md`, section "Sensor diagnostics".

## Modules after the first bench run

- **Module 2 is out of the array.** It answered and passed set-up but gave 0
  frames in t04 and t05, and the fault moved with the module to another
  channel. The cause is not known: its `DIAG` line was never read.
- **The spare, module 9, is in its place.** Its CS and SAO links are not
  soldered yet; they are wired on the breadboard for now (see
  [t02](tests/t02_mux_scan.md)). It runs a little slow, inside ±4 %.
- **There is no spare left.** T8 (mounting comparison) needs one. Buy one or
  two more modules.
- **Module 4 stays in use.** It runs 2.9 % slow, which is inside the limit.
- **Modules 2 and 4 had been swapped to find the fault, and were not swapped
  back.** So module 4 is on multiplexer channel 2 (I2) and module 9 is on
  channel 4 (I4). Write the module number next to each sensor in the checklist.
- **The rate limit in t04 and t05 is ±4 %** (it was ±2 %). The measured rates
  were −2.9 %, −1.9 % and +1.2 %, and they follow the module. The reasons are
  on the [t04](tests/t04_throughput.md) page. Write each sensor's measured
  rate into the checklist: the host needs it.
- That t04 run printed `RESULT: PASS` with a sensor at 0 frames. This was a
  fault in the test; t04 now fails on any frame count outside the limit.

## Notes on t13 (silent sensors)

- **t13 itself has not run on hardware yet.** A sensor that answers but gives
  no frames for
  more than 1 s is now reset and set up again during the run, at most once
  per second per sensor. This is the fault module 2 showed, if its cause was
  a chip reset after set-up. The same re-initialisation is in t05, and there
  it has run on hardware: on 2026-12-09 I4 was reset by a knock and was back
  in service after 1.05 s (see the t05 notes below).
- **One such re-initialisation holds the loop for about 42 ms.** The other
  sensors are read about 46 ms after their previous readout that one time
  (about 19 of the 170 frames their buffers hold), so the `longest gap` of a
  run with a re-initialisation is about 46 ms, not 20 ms.
- **A re-initialisation that worked does not fail t13,** but the report lists
  it. Without a pulled wire it means the chip reset by itself: look at that
  module's supply.
- **It cannot be provoked reliably by hand,** see the
  [t13](tests/t13_recovery.md) page.

## Notes on t05 (I2C errors, silent sensors)

- **Changed after the breadboard run of 2026-12-04** (I5 printed `0.00` from
  knock 18 on, 57 I2C errors, `PASS`): t05
  now lists I2C errors per sensor, prints `--` for a sensor with no data in a
  knock's window, and resets and sets up again a sensor that gives no data
  for more than 1 s in phase 2, as t13 does. A sensor still silent or not
  answering at the end fails the test; I2C errors alone do not.
- **Run on hardware in this form twice, on the breadboard with loose
  modules.** 2026-12-05 (`results/2026-12-05_133609_t05_verbose.log`): no
  I2C error, no sensor lost, so the new paths were not exercised.
  2026-12-09 (`results/2026-12-09_164726_t05_verbose.log`): both were. I4
  was reset by a knock (its registers back at power-on values), printed `--`
  for one knock and was back in service after 1.05 s; I3 timed out with the
  bus hung, printed `--` for two knocks and was back after 2.35 s. The test
  ended `PASS` with both listed. Still to do: the knock part on the
  assembled plate.
- **`--features knock-bench/verbose`** prints each I2C error when it happens,
  at most 10 lines per second. Whether 10 lines per second leave the 20 ms
  readout undisturbed has not been measured.
- **The 100 ms pause after a re-initialisation is a guess.** That sensor is
  left out of the knock detection for that time, so its start-up samples do
  not count as a knock. If a `knock` line appears right after `back in
  service` with nobody knocking, the pause is too short.

## First-guess thresholds (all tests)

| Test | Value | Set it from |
|---|---|---|
| t05, t07 | knock trigger 300 mg | t06 on the mounted plate (5 × the median noise) |
| t05 | saturation flag at 15.5 g on any axis | fixed (full scale is 16 g) |
| t06 | sensor flagged when noisier than 3 × the median | experience |
| t09, t10 | trigger 60 counts for 3 samples in a row; idle RMS limit 8 counts | first t09 log; the 3 samples from the t09 log of 10 December |
| t10 | onset = 8 σ of the pre-trigger noise, at least 6 counts, for 3 samples in a row | first t10 log |
| t10 | onset guard: the last 0.5 ms (50 samples) before the trigger are not noise, and the onset is searched from there | first t10 log: the first channel's onset times, and whether a channel moves before −500 µs |
| t05, t07, t10 | 300 ms between knocks | t10 long window (T11) |

## Values not checked against a primary source

The ST documents are not in `references/` yet (LSM6DSL datasheet, UM2153 board
manual, STM32L475 datasheet).

- ADC prescaler bits and conversion time (affects the piezo sample rate; t09
  checks it).
- ADC input figures used to justify the short sampling time (5 pF, 1 kΩ). The
  5–6 pF behind the idle level is fitted to our own measurements.
- STM32L475 absolute maximum pin voltage against the 3.95 V clamp.
- LSM6DSL registers and its sensitivity at ±16 g (0.488 mg/LSB), used for the
  table reference in t00 and t06.
- Arduino header nets (D14/D15, A0–A3, D2 = PD14) are taken from the Zephyr board
  files, not from UM2153. D2 only matters for the optional logic-analyzer pin in
  t04.
- BMI160 wait after soft reset (10 ms, chosen conservatively).
- BMI160 "FIFO full" taken as a fill level of 1000 bytes or more.

In the sources these places are marked `UNVERIFIED`.

## Known limits

- **A module that has switched to SPI cannot be recovered by the firmware.** It
  ignores I2C, including the reset command. Only removing power brings it back.
  Seen on the first bench run with CS wired to the breadboard rail: seven modules
  dropped out together between t05 and t02, and a power-cycle restored them. The
  cure is a soldered CS link on each module.
- **t06:** the suggested trigger threshold is 5 × the median noise, so it
  describes the typical sensor. A sensor noisier than that can trigger by
  itself at this threshold. t06 prints what the noisiest sensor would need;
  if the two numbers are far apart, fix that sensor before using the threshold.
- **t13:** the multiplexer's RESET pin is not wired. If a sensor holds the data
  line low even after bus recovery, every sensor is reported down until that
  sensor is unplugged or the array is power-cycled.
- **t13:** the watchdog also runs while a debugger halts the program; a halt
  longer than 2 s resets the board.
- **100 kHz fallback:** t04 and t13 cannot pass at 100 kHz (the bus is too slow
  to drain nine sensors every 20 ms).
- **The test points (±12, ±4) cm (points 7, 13, 21 and 27 of the grid) lie
  on the edge of a piezo disc.** The discs are under the plate at (±13, ±5)
  cm, 1.4 cm from these points, and a disc's radius is 1.35 cm. Knock them where they are drawn, like every other point,
  and expect the largest piezo signals there (a hard knock may reach the ADC
  limits on that channel).
