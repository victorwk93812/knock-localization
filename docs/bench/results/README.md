# Bench results

Saved logs of the bench tests: the evidence behind the values in
[CHECKLIST.md](../CHECKLIST.md). Small text logs live here and are committed.
The CSV captures written by `host/bench/capture.py` are larger and go to
`data/bench/`, which git ignores; note the CSV's file name in the checklist.

## Saving a log

From `firmware/`:

```sh
cargo run --release --bin t05_odr_sat | tee ../docs/bench/results/2026-12-04_t05_soldered.log
```

- Pipe standard output only (no `2>&1`). The build lines, which contain paths
  on your machine, then stay out of the file.
- Every test page has this `tee` part in its run command already.
- If the file comes out empty although the log was on the screen, your
  `probe-rs` writes the log to standard error: add `2>&1` before the `|` and
  delete the build lines from the top of the file afterwards.
- Name: `<date>_<test>_<setup>.log`, with the date as year-month-day. The setup
  is one or two words that say what differed: `breadboard`, `soldered`,
  `mounted`, `quick`.
- A new run gets a new file. Don't overwrite an old one: a run that failed
  says as much as one that passed.
- If a run is no longer valid for the current hardware or firmware, add a row
  to the table below instead of deleting the file.

## Runs

| File | Hardware and firmware at the time | Status |
|---|---|---|
| `2026-12-03_t04_full.log` | Breadboard; CS and SAO links on the rails, not soldered; module 2 on channel 2. Firmware before the frame-count check | **Superseded.** Prints `RESULT: PASS` although I2 delivered 0 frames (a fault in the test, fixed since). Loop time, overflows and I2C errors are still valid. Run t04 again |
