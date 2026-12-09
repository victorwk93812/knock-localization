# t05_odr_sat — T5: sample rate and saturation

**Proves:** every sensor really delivers 400 samples/s, and the hardest knock you
will ever use stays inside the ±16 g range. It also shows which sensor's
connector does not survive the knocking: I2C errors are listed per sensor, and
a sensor that stops giving data is set up again and reported.

## You need

The full array; t04 passing. The **rate check** (phase 1) works on the
breadboard. The **knock check** (phase 2) only means something with the modules
mounted on acrylic, so run this test twice: now for phase 1, and again after
assembly for phase 2.

## Wiring

Same as [t02](t02_mux_scan.md).

## Steps

1. From `firmware/`:

   ```sh
   cargo run --release --bin t05_odr_sat   # plain test
   cargo run --release --bin t05_odr_sat | tee ../docs/bench/results/$(date +%F_%H%M%S)_t05.log   # same test, log saved
   ```

   The second line also saves the log; `date` puts the time, to the second, in
   the file name (see [results](../results/README.md)).
   Options for this test go after the binary name, before any `|`:

   - `--features knock-bench/quick` (short run for a first check)
   - `--features knock-bench/verbose` (print each I2C error when it happens)
   - `--features knock-bench/i2c-100k` (sensor bus at 100 kHz instead of 400 kHz)
   - Several at once, separated by commas: `--features knock-bench/quick,knock-bench/i2c-100k`

   To see every I2C error at the moment it happens, add the `verbose`
   feature (see "Verbose" below):

   ```sh
   cargo run --release --bin t05_odr_sat --features knock-bench/verbose   # plain test
   cargo run --release --bin t05_odr_sat --features knock-bench/verbose | tee ../docs/bench/results/$(date +%F_%H%M%S)_t05_verbose.log   # same test, log saved
   ```
2. **Phase 1, 10 s: don't touch anything.** The firmware counts the samples each
   sensor delivers.
3. **Phase 2 starts when LED2 turns on.** Knock on the top face right above each
   module (they hang under the plate), as hard as you ever would in use, a few
   times each. Leave at least half a second between knocks; knocks closer than
   300 ms count as one.
   On the breadboard set-up, just tap one module so that at least one knock is
   registered.
4. Press the **blue button** to finish.

## What the log shows

Phase 1, per sensor:

```text
I3: 400.6 frames/s (4006 frames in 10000 ms; expected 400 +-4 %)
```

Phase 2, per knock, the peak |a| of every sensor in g (gravity included):

```text
INFO: knock 4: peak |a| in g: I0 1.02 I1 1.10 I2 3.85 I3 9.71 ...
```

and `knock N: Ik SATURATED` if any axis reached 15.5 g.

**`--` in place of a number means "no data"**: that sensor delivered nothing
in the 60 ms after the knock. It is not a reading of 0 g (a resting sensor
shows about 1.00), and it does not count toward saturation or the worst peak:

```text
INFO: knock 18: peak |a| in g: I0 1.00 I1 1.02 I2 1.06 I3 1.00 I4 1.01 I5   -- I6 0.99 I7 0.96 I8 0.96
```

The last lines give the number of knocks, the worst peak, the I2C errors of
each sensor that had any, their total, and whether every sensor was still
delivering data at the end:

```text
INFO: worst peak: 11.81 g on I8 (knock 34); full scale is 16 g per axis
INFO: I5 (mux ch5, 0x68): 57 I2C errors (57 NACK, 0 timeout, 0 other)
INFO: 57 I2C errors, 0 bus recoveries during the run
INFO: I5 (mux ch5, 0x68): fell silent 1 times; 1 re-initialisation attempts, 1 put it back in service; longest silent time 1070 ms
INFO: I2C errors or a silent sensor during knocking point to that sensor's connector: seat or solder it. The errors do not fail this test (t03 and t04 judge the bus)
PASS: no sensor silent or not answering at the end (1 re-initialised during the run)
```

`t = … s` in the lines below is the time since the board started: the same
clock as the number at the start of every log line.

### A sensor that stops giving data (phase 2)

A hard knock next to a module can shake its connector. The chip then loses
power for a moment and resets: it still answers, but its buffer stays empty.
The firmware handles this as [t13](t13_recovery.md) does:

- No data for more than 1 s: the sensor is **silent**. Its registers are
  logged once (`DIAG` line), then it is reset and set up again as at start-up.
  If that does not work it is tried again once per second.

  ```text
  INFO: I5 (mux ch5, 0x68): DIAG: PMU_STATUS=0x00 ... => chip is back at its reset values
  INFO: t = 24.812 s: I5 (mux ch5, 0x68): silent 1.02 s, re-initialising (attempt 1)
  INFO: t = 24.854 s: I5: back in service after 1.06 s
  ```

  If the attempt fails: `WARN: t = … s: I5: re-initialisation failed (…); next
  attempt in 1000 ms`, with a second `DIAG` line before it.
- If the sensor does not answer at all, the log says so once and the sensor
  is left out of the readout and checked once per second (every 2 s if the
  check hung the bus). When it answers again it is set up again, with the
  same `silent …, re-initialising` and `back in service` lines:

  ```text
  INFO: I5 (mux ch5, 0x68): DIAG: registers could not be read: Bus(Nack)
  WARN: t = 24.812 s: I5 (mux ch5, 0x68): does not answer (Bus(Nack)); left out of the readout and probed until it answers again
  ```

  A sensor whose readout hangs the bus (`Timeout`) is left out at once, not
  after 1 s, so the others keep being read.
- `I5: delivers frames again after … s, without a re-initialisation` means
  the data came back by itself.
- One re-initialisation holds the loop for about 42 ms. It is never started
  while a knock's 60 ms window is open, and only one sensor is handled per
  20 ms round. The other sensors lose nothing: their buffers hold 425 ms.
- For 100 ms after a re-initialisation that sensor is left out of the knock
  detection and the peaks (its start-up samples must not look like a knock).
  A knock in that time shows `--` for it.
- Nothing is re-initialised in phase 1: that would spoil the rate. A sensor
  that is silent there fails the rate check, and phase 2 sets it up again
  right at its start.
- A sensor that was not ready at start-up is not looked at again.

### Verbose: every I2C error when it happens

Build with `--features knock-bench/verbose` (run command in the Steps). Each
failed readout then prints one line: time, sensor, where it sits, phase, kind
of error.

```text
WARN: t = 27.412 s: I5 (mux ch5, 0x68): I2C error in phase 2: Bus(Nack)
```

`Bus(...)` is a transfer to the sensor, `Mux(...)` the channel switch before
it; `Nack` = no answer, `Timeout` = the bus hung, `Other` = a bus error.

**At most 10 such lines are printed per second.** The rest of that second is
summed up in one line: `... and 37 more I2C errors not shown (at most 10 lines
per second)`. A dead contact gives 50 errors per second, and that many log
lines could hold up the 20 ms readout. The counts at the end are always
complete, with or without the feature.

Not counted and not printed: the once-per-second checks of a sensor already
reported as `does not answer`.

## Pass

- Every sensor between 384 and 416 samples/s (400 ± 4 %).
- At least one knock detected.
- No axis saturated.
- No sensor silent or not answering at the end (no data in the last second
  before the button).

I2C errors do **not** fail this test: phase 2 is hard knocking, and the bus is
judged by [t03](t03_bus_soak.md) and [t04](t04_throughput.md). A sensor that
fell silent and was brought back does not fail it either. Both are reported,
and both point to that sensor's connector: fix it before recording data.

### Why ±4 % and not the datasheet's ±1 %

The BMI160 datasheet gives the output data rate ±1 %. The test measures it
against the board's 16 MHz oscillator, which adds about ±1 %, and our modules
measured −2.9 %, −1.9 % and +1.2 %: the deviation follows the module, not the
wiring. Nothing in the design needs exactly 400 Hz, because every batch is
stamped with the board's time and the host uses each sensor's measured rate.
±4 % passes these modules and still catches a broken one.

## Write down

**Each sensor's rate in frames/s** (the host needs them later; the checklist has
a row for them); the worst peak in g and on which sensor; every sensor with
I2C errors or a `fell silent` line, and which knocks came before it.

## If it fails

| Symptom | Likely cause |
|---|---|
| One sensor shows 0 samples/s, with a `DIAG` line after it | It answers but gives no data. Read the `DIAG` line: see "Reading a DIAG line" in [STATUS.md](../STATUS.md) |
| One sensor shows 0 samples/s, `DIAG: registers could not be read` | It stopped answering. Run t02. If t02 passes after unplugging USB for 5 s, the module had switched to SPI: see the t02 fault table |
| One sensor's rate is more than 4 % off | That module's oscillator is far out of tolerance: replace the module (there is no spare at the moment, see [STATUS.md](../STATUS.md)) |
| All rates off by the same amount | The board's clock, not the sensors. Report the numbers |
| No knock detected | Trigger is 300 mg of dynamic acceleration. On loose modules a tap on the table may not reach it: tap the module itself |
| `--` on one sensor after knocking next to it, I2C errors on the same sensor | Its connector: the knock shook it loose. Seat or solder it. With `fell silent … put it back in service` the chip had reset and was set up again; the test passes, fix the connector anyway |
| `--` on one sensor in one or two knock lines only, no `fell silent` line | A contact that bounced for less than a second. Same connector |
| `silent …, re-initialising` every second on one sensor; `answers but delivered no frames` at the end | The chip answers but will not run. Read its `DIAG` lines: see "Reading a DIAG line" in [STATUS.md](../STATUS.md) |
| `does not answer`; `not answering at the end` | The connector is open, or the module switched to SPI when its power came back (CS on the breadboard rail, see the [t02](t02_mux_scan.md) fault table): unplug USB for 5 s |
| I2C errors on every sensor behind the multiplexer, mostly `Mux(...)` | The multiplexer's own wires, not the sensors' |
| `run abandoned after 21 bus recoveries` | A sensor or wire keeps the bus stuck. The `Timeout` lines of a `verbose` run name the sensor |
| Saturation | Knock softer and make that the rule for the dataset, or note it as a limit in the report. The range is already at its maximum |
