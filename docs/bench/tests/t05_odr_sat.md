# t05_odr_sat — T5: sample rate and saturation

**Proves:** every sensor really delivers 400 samples/s, and the hardest knock you
will ever use stays inside the ±16 g range.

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
   cargo run --release --bin t05_odr_sat | tee ../docs/bench/results/2026-12-04_t05_breadboard.log
   ```


   `tee` shows the log and saves it. Use today's date and a word for your
   set-up in the file name; see [results](../results/README.md).
2. **Phase 1, 10 s: don't touch anything.** The firmware counts the samples each
   sensor delivers.
3. **Phase 2 starts when LED2 turns on.** Knock right next to each module, as
   hard as you ever would in use, a few times each. Leave at least half a second
   between knocks; knocks closer than 300 ms count as one.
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

and `knock N: Ik SATURATED` if any axis reached 15.5 g. The last lines give the
number of knocks and the worst peak.

## Pass

- Every sensor between 384 and 416 samples/s (400 ± 4 %).
- At least one knock detected.
- No axis saturated.

### Why ±4 % and not the datasheet's ±1 %

The BMI160 datasheet gives the output data rate ±1 %. The test measures it
against the board's 16 MHz oscillator, which adds about ±1 %, and our modules
measured −2.9 %, −1.9 % and +1.2 %: the deviation follows the module, not the
wiring. Nothing in the design needs exactly 400 Hz, because every batch is
stamped with the board's time and the host uses each sensor's measured rate.
±4 % passes these modules and still catches a broken one.

## Write down

**Each sensor's rate in frames/s** (the host needs them later; the checklist has
a row for them); the worst peak in g and on which sensor.

## If it fails

| Symptom | Likely cause |
|---|---|
| One sensor shows 0 samples/s, with a `DIAG` line after it | It answers but gives no data. Read the `DIAG` line: see "Reading a DIAG line" in [STATUS.md](../STATUS.md) |
| One sensor shows 0 samples/s, `DIAG: registers could not be read` | It stopped answering. Run t02. If t02 passes after unplugging USB for 5 s, the module had switched to SPI: see the t02 fault table |
| One sensor's rate is more than 4 % off | That module's oscillator is far out of tolerance: replace the module (there is no spare at the moment, see [STATUS.md](../STATUS.md)) |
| All rates off by the same amount | The board's clock, not the sensors. Report the numbers |
| No knock detected | Trigger is 300 mg of dynamic acceleration. On loose modules a tap on the table may not reach it: tap the module itself |
| Saturation | Knock softer and make that the rule for the dataset, or note it as a limit in the report. The range is already at its maximum |
