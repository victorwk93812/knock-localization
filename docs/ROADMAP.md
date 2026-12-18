# Roadmap

What is done, what comes next and in which order. The milestones M1–M6 are
those of [the proposal](../Final_Proposal_v2_EN.md), §9. Each step names the
page that tells how to do it.

**Status on 17 December 2026.** Update this page when a step is finished.

| Milestone | Content | State |
|---|---|---|
| M1 | Module preparation; breadboard bring-up (t00–t06, t09) | Done; results in [bench/STATUS.md](bench/STATUS.md) |
| M2 | Plate assembly; tests on the plate | Assembled; t02, t09, t06, t05 and T7 ran on 16 December (T7 missed its symmetry criterion); t10 open |
| M3 | Collection mode; record the dataset | Software written, **never run on the board**; no data yet. Step by step: [app/benchmark2-guide.md](app/benchmark2-guide.md) |
| M4 | Benchmark 1 live with the avatar | Ran on the board on 16 December: 93.3 % of 90 knocks, target 95 %; the early RMS ran on 17 December and showed no clear advantage (86.7 % against 85.6 % in the same session) |
| M5 | Benchmark 2 methods offline; best one live | Offline pipeline written, tested on synthetic data only; live part not started. Running the evaluation and reading its outputs: [app/benchmark2-guide.md](app/benchmark2-guide.md), section 7 |
| M6 | Evaluation, report, rehearsal | Report and slides drafted; result slots empty |

## Order of work

Each step depends on the ones before it unless it says otherwise.

### 1. Tests on the assembled plate

In this order; stop at the first one that fails. Details:
[bench/assembly.md](bench/assembly.md), "After assembly".

| Test | What it decides |
|---|---|
| [t02](bench/tests/t02_mux_scan.md) | All nine sensors still answer after gluing |
| [t09](bench/tests/t09_piezo_dc.md), on battery, part "On the assembled plate" | Discs and leads survived; **whether ordinary knocks drive the piezo inputs to the ADC limits** |
| [t06](bench/tests/t06_noise.md) on the plate | Noise per sensor → `TRIGGER_MG`; a taut or touching wire shows here |
| [t05](bench/tests/t05_odr_sat.md), knock part | Hardest knock above each module stays below 15.5 g |
| [t07](bench/tests/t07_capture.md) as T7, then `capture.py --mode gain-solve` | Gains c_0…c_8 |

### 2. Benchmark 1, first run

[app/benchmark1.md](app/benchmark1.md) and `host/live/README.md`.

1. Paste the gains into `firmware/knock-app/src/config.rs` (`GAINS_PEAK`);
   set `TRIGGER_MG` from t06.
2. Run `knock_live` with the host program. Go through "First run: what to
   look at" in the Benchmark 1 page.
3. Tune the guard ratio (`RATIO_PEAK`) on knocks at known zones.
4. `host/live/evaluate.py`: accuracy and confusion matrix. Target: at least
   95 % for knocks near cell centres (proposal §7.4).

Done on 16 December 2026 with the peak feature: 93.3 % of 90 knocks, with a
T7 that did not meet its criterion ([bench/STATUS.md](bench/STATUS.md), notes
on t07). That configuration is the default build and the one for the demo.

5. **Done on 17 December 2026:** the early RMS evaluated on the board. It is
   the Cargo feature `early-rms` of `knock-app` (`cargo run --release -p
   knock-app --bin knock_live --features early-rms`; it brings its own ratio
   and gains, and no file is edited), followed by item 4. One person, 90
   knocks each, same session, firmware 0.2.0:

   | Build | Correct | Uncertain | Wrong | Accuracy |
   |---|---|---|---|---|
   | peak, `RATIO` 1.05, demo gains | 77 | 3 | 10 | 85.6 % |
   | early RMS, 4 samples, gains 1.0, `RATIO` 1.10 | 78 | 8 | 4 | 86.7 % (95.1 % of the 82 answered) |

   With the guard off in a replay: 79 correct for the peak against 84 for
   the early RMS. No clear advantage on the board: the 98 % of the T7
   recordings (216 of 220 knocks, against 167 for the peak) was not
   reproduced. The peak stays the default (Benchmark 1 page, "The zone
   feature").

### 3. Piezo timing: t10

[t10](bench/tests/t10_piezo_time.md) (T10), then its long window (T11).

- T10 shows whether the arrival order and the time differences are as the
  geometry predicts, and gives a first wave speed. Methods 2b–2d use the
  piezo data; 2c depends on it entirely.
- T11 gives the ring-down of the plate → `REFRACTORY` in `knock_live` and
  `knock_collect` (300 ms until then).

Not needed for step 2. Needed before step 5 is trusted.

### 4. Collection mode, first run

**Follow [app/benchmark2-guide.md](app/benchmark2-guide.md), section 2**: the
flash command, the checklist with the expected values and what to do when
one differs, and the short session. The references behind it are
[app/collect.md](app/collect.md) (firmware) and `host/collect/README.md`
(recorder). In short:

1. Flash `knock_collect`, on battery. Read the three `# status` lines against
   "First run: what to look at": no lost ADC samples, no FIFO overflows, the
   timing numbers inside the budget. **The firmware's timing rests on
   estimates until this run.**
2. A short session with the recorder (a few points, a few knocks). Check the
   label warnings, the clipping counts and that `summary` shows what was
   knocked.
3. Run the analysis on that short session
   ([app/benchmark2.md](app/benchmark2.md)): it proves the chain from plate
   to result table before 525 knocks are recorded.

### 5. Record the dataset

Proposal §7.1. On battery, plate and wires as they will stay
([assembly.md](bench/assembly.md), "Keep fixed from now on").

**Follow [app/benchmark2-guide.md](app/benchmark2-guide.md)**: section 3 has
the plate with the 35 points and a 1:1 template to print, section 4 the
sessions in order with the command for each and which are the minimum,
sections 5 and 6 what to do during and after a session, section 8 what to
keep.

| Set | Content |
|---|---|
| `main` | 35 points × 15 knocks, medium force, fingertip or knuckle; one session per person, at least two people |
| `soft`, `hard` | Soft and hard knocks |
| `pen` | Light pen tap |
| `object` | An object resting on the plate |
| `stranger` | A person not in the main set |
| `typing` | Someone typing on the same table |

A person is recorded as a tag (`A`, `B`), never a name. The data stays in
`data/collect/`, which is not in the repository.

### 6. Benchmark 2 offline

`uv run python -m locate evaluate …` on the recorded sessions gives the table
of methods × splits and the figures. Then, with real data:

- settle the values that are guesses today ("The numbers that are guesses" in
  [app/benchmark2.md](app/benchmark2.md)): onset threshold and guard,
  band-pass, one wave speed for all paths, how clipped peaks are used;
- compare against Benchmark 1 and the 3.2 cm floor. Target: median error of
  2 cm or less on positions not seen in training (proposal §7.4).

### 7. Benchmark 2 live

Not started. The best method running live: the plate map with the estimated
point, the avatar turning toward the knock (proposal §6.2). Decide after
step 6 which method, and whether it runs on the host or on the board.

### 8. Evaluation and rehearsal

- T12: latency from knock to avatar (phone at 240 frames/s) and false
  triggers per 10 minutes, idle and with table activity (proposal §7.3).
- [t13](bench/tests/t13_recovery.md): recovery from a bus fault.
- Fill the result slots of the report (`report/`) and the slides
  (`slides/progress-1/`).

## Known open points

| Point | Where it matters | State |
|---|---|---|
| One-sample spikes on A0, A1, A3 (about 320 per second, up to about 55 counts) | Piezo trigger, onsets | Triggers ignore them since 10 December; source unknown ([bench/STATUS.md](bench/STATUS.md)) |
| Charger hum on the piezo inputs | Every piezo step | Run on battery; a hum-proof trigger is not planned yet |
| Clipping of the piezo inputs on hard knocks | Piezo amplitudes as features | Decided by t09 on the plate; a capacitor across each disc is the fallback |
| Sensor bus uses blocking transfers | Processor time in `knock_collect` | Retry DMA after the demo if the first collection run is short of time |
| Table-bump rejection with the onboard LSM6DSL | False triggers (T12) | Not started |
| Poisson's ratio 0.35, definition of "near cell centres" | Report | Open decisions |
