# t04_throughput — T4 and T14: throughput and supply current

**Proves:** the firmware can empty nine sensor buffers every 20 ms for ten minutes
without losing a sample (T4). The same run is the steady load for measuring the
total 3.3 V current (T14).

## You need

The full array as in t02/t03; t03 passing at 400 kHz. Multimeter. Optional: logic
analyzer.

## Wiring

Same as t02, plus:

- **For T14:** the meter in series in the supply. Unplug USB. Remove the wire
  from the board's 3V3 pin to the breadboard + rail and put the meter there: red
  probe to the board's 3V3, black probe to the + rail, red lead in the **mA**
  jack. Plug USB back in.
- **Optional:** logic analyzer channel on Arduino **D2**, ground on GND. D2 is
  high while a readout round runs and low while the loop waits: pulse width =
  loop time, period = 20 ms.

## Steps

1. Smoke run (10 s): add `--features knock-bench/quick`.
2. Full run, 10 minutes:

   ```sh
   cargo run --release --bin t04_throughput   # plain test
   cargo run --release --bin t04_throughput | tee ../docs/bench/results/$(date +%F_%H%M%S)_t04.log   # same test, log saved
   ```

   The second line also saves the log; `date` puts the time, to the second, in
   the file name (see [results](../results/README.md)).
   Options for this test go after the binary name, before any `|`:

   - `--features knock-bench/quick` (short run for a first check)
   - `--features knock-bench/i2c-100k` (sensor bus at 100 kHz instead of 400 kHz)
   - Several at once, separated by commas: `--features knock-bench/quick,knock-bench/i2c-100k`

   Leave the sensors alone. A summary line appears every 60 s.
3. **T14:** read the meter while it runs and write the value down.
4. Afterwards: unplug USB, take the meter out, put the supply wire back, and
   **move the meter's red lead back to the V/Ω jack**.

## What the log shows

Every 60 s and in a final table per sensor:

- **loop time** min / avg / max in µs: how long one round over all nine sensors
  takes;
- **highest buffer level** per sensor in frames: about 8 is normal (400 Hz ×
  20 ms), 170 is full;
- **overflows**: must stay 0;
- **frames received** against 400 Hz × elapsed time;
- **I2C errors** per sensor.

## Pass

- All nine sensors configured. "Configured" means the settings were read back
  as written and the sensor's buffer was seen to fill.
- Every sensor's frame count within ±4 % of 400 Hz × run time. A sensor with no
  frames fails. There is one `PASS`/`FAIL` line per sensor after the table.
- 0 overflows, 0 I2C errors.
- Maximum loop time below 20 000 µs.
- T14: the current is a few tens of mA at most (each BMI160 draws well under
  1 mA; power LEDs on the modules dominate). Far more means a short or a wrong
  part.

### Why ±4 % and not the datasheet's ±1 %

The BMI160 datasheet gives the output data rate ±1 %. The test measures it
against the board's 16 MHz oscillator, which adds about ±1 %, and our modules
measured −2.9 %, −1.9 % and +1.2 %: the deviation follows the module, not the
wiring. Nothing in the design needs exactly 400 Hz, because every batch is
stamped with the board's time and the host uses each sensor's measured rate.
±4 % passes these modules and still catches a broken one.

## Write down

Overflows, maximum loop time in ms, highest buffer level, supply current in mA,
and **each sensor's measured rate** (the `dev %` column: rate = 400 × (1 + dev / 100)
frames/s). The host needs these rates later; the checklist has a row for them.

## If it fails

| Symptom | Likely cause |
|---|---|
| A sensor `MISSING` at the start | It does not answer. Re-run t02 |
| A sensor `NOT READY` at the start, or `NO FRAMES` at the end | It answers but gives no data. Read its `DIAG` line: see "Reading a DIAG line" in [STATUS.md](../STATUS.md) |
| One sensor's frame count more than 4 % off | That module's clock is out of any tolerance: replace the module. Compare with t05 first |
| Maximum loop time above 20 ms now and then | Bus retries: go back to t03. If built with `i2c-100k`, this is expected |
| Overflows on one sensor | That sensor's readout fails intermittently: its wires |
| Frame count off by the same amount on every sensor | The board's clock, not the sensors. Compare with t05 and report the numbers |
| Meter reads 0 mA and nothing works | Blown meter fuse, or the lead is in the wrong jack |
