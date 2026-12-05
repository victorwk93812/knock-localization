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
