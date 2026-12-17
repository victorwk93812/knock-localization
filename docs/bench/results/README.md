# Bench results

Saved logs of the bench tests: the evidence behind the values in
[CHECKLIST.md](../CHECKLIST.md). Small text logs live here and are committed.
The CSV captures written by `host/bench/capture.py` are larger and go to
`data/bench/`, which git ignores; note the CSV's file name in the checklist.

## Saving a log

Every test page gives its run command twice: a plain line, and the same line
with `tee`, which shows the log and saves it here. From `firmware/`:

```sh
cargo run --release --bin t05_odr_sat | tee ../docs/bench/results/$(date +%F_%H%M%S)_t05.log
```

- **File name:** `<date>_<time>_<test>.log`, for example
  `2026-12-05_143207_t05.log`. `date` fills in the date and the time to the
  second, so a new run never overwrites an old one. A run with a build option
  gets it as a suffix (`_t05_verbose.log`).
- **PowerShell** has no `date +…`: use
  `$(Get-Date -Format yyyy-MM-dd_HHmmss)` in its place.
- **Pipe standard output only** (no `2>&1`). The build lines, which contain
  paths on your machine, then stay out of the file. If the file comes out
  empty although the log was on the screen, your `probe-rs` writes the log to
  standard error: add `2>&1` before the `|` and delete the build lines from
  the top of the file afterwards.
- **Say what the hardware was** in the table below: the file name no longer
  does. Add a row for each run worth keeping, and mark a run that is no longer
  valid instead of deleting it. A run that failed says as much as one that
  passed.
- Files from before 5 December 2026 are named `<date>_<test>_<setup>.log`.

## Runs

| File | Hardware and firmware at the time | Status |
|---|---|---|
| `2026-12-03_t04_full.log` | Breadboard; CS and SAO links on the rails, not soldered; module 2 on channel 2. Firmware before the frame-count check | **Superseded.** Prints `RESULT: PASS` although I2 delivered 0 frames (a fault in the test, fixed since). Loop time, overflows and I2C errors are still valid. Run t04 again |
| `2026-12-04_t02_soldered.log` | Breadboard; all modules soldered and trimmed; after the unused CS and SAO wires were pulled out | **PASS** (`RESULT: PASS (0 failed)`): mux at 0x70, all 8 channels and I8 OK. This is not the failed run that this row described until 10 December. That run, of the same day, has no saved log: the bus hung when channel 2 was switched on (SDA and SCL both low) and the other failures followed from that; it was fixed by re-seating the wiring, cause not recorded. Whether this file is the run right after the re-seating is not recorded either |
| `2026-12-04_t04_breadboard.log` | Breadboard, soldered modules, firmware with the ±4 % limit | PASS. 0 I2C errors; loop max 19 357 µs |
| `2026-12-04_t05_breadboard.log` | Same | Rates valid. Knock part: I5 dropped out after hard knocks next to it (prints 0.00 from knock 18; 57 I2C errors) and the test still passed. A fault in the test, fixed since |
| `2026-12-04_t06_breadboard.log` | Same | PASS. Median 4.66 mg |
| `2026-12-05_131612_t02.log` | Breadboard, soldered modules, 4 wires per module | PASS |
| `2026-12-05_131714_t03.log` | Same | PASS. 10⁶ transfers in 156 s, 0 errors |
| `2026-12-05_132410_t04.log` | Same | PASS. 0 I2C errors; loop max 19 357 µs; rates −2.84 % to +1.28 % |
| `2026-12-05_133609_t05_verbose.log` | Same; firmware with per-sensor errors and re-initialisation | Rates valid (388.5–405.0 /s). No I2C error, no sensor lost. `RESULT: FAIL` only because one knock saturated I6; the knock part is not valid with loose modules and is repeated on the plate |
| `2026-12-05_165445_t06.log` | Same | PASS. Median 4.51 mg, noisiest I1 4.76 mg, suggested threshold 22.6 mg. **The breadboard reference for T6** |
| `2026-12-09_163206_t09.log` | Breadboard; piezo front end with 100 kΩ bias and 10 kΩ + 10 kΩ divider; discs loose on the table; laptop on battery; firmware with the 1900 ± 150 limit | Idle checks all PASS: sample rate 100 006 S/s; idle mean 1908.2 / 1908.5 / 1894.3 / 1893.3 counts; RMS 2.47 / 2.48 / 1.03 / 2.43. 13 knocks, every channel answers its own disc; hard knocks reach both ADC limits (expected), board keeps running. Stopped with Ctrl+C, so there is no `RESULT` line. **The reference for T9** |
| `2026-12-09_164649_t02.log` | Breadboard, last check before gluing | PASS |
| `2026-12-09_164726_t05_verbose.log` | Same; modules loose on the table, knocked hard | `RESULT: PASS`, rates 388.6–405.3 /s, but **two wiring warnings**: I4 was reset by a knock (NACK, then its registers at power-on values; re-initialised after 1.05 s), and later the mux did not answer once and the bus hung with SDA and SCL both low while I3 was read (timeout, bus recovery, I3 re-initialised after 2.35 s). Both point to a supply or ground contact that opens under shock, around channels 3 and 4. First run in which the timeout and re-initialisation paths were exercised on hardware; both recovered without help. Peaks of 17.6 g and 18.8 g (vector sum; no single axis reached 15.5 g) are from loose modules and are not the T5 result |
| `2026-12-09_164852_t09.log` | Same; on battery | PASS. Idle mean 1908.0 / 1908.3 / 1894.2 / 1893.1 counts, RMS 2.52 / 2.52 / 1.44 / 2.43; 7 knocks |
| `2026-12-16_111329_t02_glued.log` | **Assembled plate**: all nine modules and the four discs glued under the plate, sensor supply leads soldered; first test after gluing | PASS: mux at 0x70, all 8 channels and I8 found |
| `2026-12-16_111424_t09_glued.log` | Assembled plate; firmware with the three-sample trigger and the spike count | Idle checks all PASS: sample rate 100 010 S/s; idle mean 1909.2 / 1909.2 / 1800.5 / 1893.4 counts (A2 about 94 counts lower than on the breadboard, inside the limit); RMS 2.63 / 2.53 / 2.22 / 2.50. One-sample spikes: 232 / 221 / 0 / 227 per second on A0–A3, largest 90 counts; no trigger in the 11 s between arming and the first knock. 4 knocks above the discs: each drives at least one input to an ADC limit (0 or 4095). The log ends after the fourth knock and has no `RESULT` line. **The run of T9 on the plate** |
| `2026-12-16_111549_t06_glued.log` | Assembled plate | PASS. Median 4.56 mg, noisiest I2 4.99 mg, suggested threshold 22.8 mg; table reference 3.08 mg. **The plate reference for T6** |
| `2026-12-16_112517_t05_verbose_glued.log` | Assembled plate; hard knocks on the top face above the modules | PASS. Rates 388.5–405.0 /s; 9 knocks, 0 saturated; worst peak 15.20 g on I7 (limit 15.5 g on an axis); no I2C error, no sensor re-initialised. **The knock part of T5** |
