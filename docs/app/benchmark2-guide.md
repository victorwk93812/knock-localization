# Benchmark 2 at the plate: from flashing to a result table

One page to follow at the plate. It tells in which order to do things, which
command to type, what should come out, and what to do when it does not. The
details are on four other pages; this page links to them and does not
replace them:

- [collect.md](collect.md): the firmware `knock_collect`;
- [`host/collect/README.md`](../../host/collect/README.md): the recorder on
  the laptop and the dataset format;
- [benchmark2.md](benchmark2.md): the offline evaluation `host/locate`;
- [benchmark2-live.md](benchmark2-live.md): the live part, which trains on
  the sessions recorded with this page.

> **State on 24 December 2026.** t10 ran on the plate on 18 December
> (section 2.2). The first version of `knock_collect` ran the same evening
> and counted knocks with nobody at the plate: reading the accelerometers
> while it waited disturbed the piezo inputs. The present version keeps the
> sensor bus silent while it waits (pull request #49,
> [collect.md](collect.md), "Why the sensor bus is silent while armed"); it
> ran in two short check sessions on 21 December without a knock that nobody
> made. On 23 and 24 December the sessions of two people were recorded with
> this page and evaluated, 1705 knocks:
> [benchmark2.md, Results](benchmark2.md#results-24-december-2026). The example
> outputs below are still synthetic or simulated and say so. The commands
> that need the board are marked **board**. What was seen on the board so far is in
> [STATUS.md](../bench/STATUS.md), "Notes on knock_collect".

Contents: [1 Overview](#1-overview) ·
[2 Before the first session](#2-before-the-first-session) ·
[3 Marking the plate](#3-marking-the-plate) ·
[4 The recording plan](#4-the-recording-plan) ·
[5 During a session](#5-during-a-session) ·
[6 After a session](#6-after-a-session) ·
[7 Evaluation](#7-evaluation) ·
[8 What to bring back](#8-what-to-bring-back) ·
[9 Troubleshooting](#9-troubleshooting) ·
[The figures of this page](#the-figures-of-this-page)

## 1. Overview

![From the plate to the result table](img/b2-guide-overview.png)

- **Record.** The board runs `knock_collect`. For every knock it sends the
  raw samples of the nine accelerometers and the four piezo discs to the
  laptop. The recorder shows which point to knock and when, takes each knock
  for that point, checks it and writes it to a session directory.
- **Check and analyse.** After each session three short commands show
  whether it is usable. When the sessions are recorded, one command
  evaluates every method on them and writes the tables and figures.
- **Live.** `locate train` fits a method on the recorded sessions and
  `locate live` shows the estimated point on the plate map while you knock:
  [benchmark2-live.md](benchmark2-live.md). It runs with the same firmware
  and trains on the sessions recorded with this guide; this guide gives no
  commands for it.

You need three terminals:

| Terminal | Directory | For |
|---|---|---|
| 1 | `host/` | the recorder |
| 2 | `firmware/` | flashing, and the firmware's log |
| 3 | `host/` | the checks and the evaluation |

Once, in `host/`:

```sh
uv sync
```

## 2. Before the first session

### 2.1 On battery

**Unplug the laptop's charger** before every step that uses the piezo inputs:
t10, every session, every check below. The charger puts 50/60 Hz
interference on the inputs. With it, `knock_collect` either never arms
(`# waiting: …`) or triggers without a knock
([STATUS.md](../bench/STATUS.md), notes on t09). Charge the laptop before you
start: the main set alone takes about 20 minutes per person.

Nothing else on the table that shakes it. Plate, feet and wires as they will
stay ([assembly.md](../bench/assembly.md), "Keep fixed from now on").

### 2.2 t10 on the plate first

**Board.** [t10](../bench/tests/t10_piezo_time.md) ran on the plate on 18
December 2026 ([STATUS.md](../bench/STATUS.md), "Notes on t10"): after a
loose jumper wire on the input of P2 was reconnected, P2 was first and P3
second in 10 of 10 knocks at (−8, 4) cm, with a wave speed of 278–380 m/s
(median 334 m/s). The ring-down (T11) has not been measured. Run t10 again
(file 3 is enough, two minutes) whenever a piezo wire was touched, and before
the main sessions if they are on another day; it answers three questions
that cannot be repaired in a recording afterwards:

| Question | Why it matters for the dataset |
|---|---|
| Is the disc nearest to the knock the first to fire, every time? | A crossed pair of piezo wires, or a disc that is poorly glued, makes every arrival time wrong. Method 2c uses nothing else |
| Do the first channel's onsets stay well after −500 µs, also for centre knocks? | `knock_collect` keeps 1 ms before the trigger, the same as t10. If the signal needs longer to rise, the start of the knock is outside the window in **every** recorded knock. The constants are in the firmware and must be changed before recording, not after |
| How long does the plate ring (T11, the long window)? | It sets the time between two knocks (`REFRACTORY` in `firmware/knock-app/src/config.rs`, used by `knock_live` and `knock_collect` alike; 300 ms until measured). Too short: one knock is recorded twice |

Short form; the t10 page has the full steps and the pass criteria:

```sh
# terminal 1, host/, first
uv run bench/capture.py --port /dev/ttyACM0 --out ../data/bench
# terminal 2, firmware/
cargo run --release --bin t10_piezo_time | tee ../docs/bench/results/$(date +%F_%H%M%S)_t10.log
```

1. File 1: three knocks beside each disc, P0, P1, P2, P3 in that order.
   Expected: in `order`, the disc you knocked beside is first.
2. File 2: ten knocks on the centre mark. Expected: the four onsets within
   about 100 µs of each other.
3. File 3: ten knocks at (−8, 4) cm, then
   `uv run bench/capture.py --replay ../data/bench/<file3>.csv --known-pos=-8,4`.
   Expected: a wave speed that is stable from knock to knock. Write it down;
   section 7 compares it with the speed the evaluation fits.
4. T11: the same test with `--features knock-bench/long-window`. Expected: a
   ring-down well under 300 ms on every channel.

If one of these fails, stop and report it before recording (section 9). A
disc that is never first, with a resting level about 100 counts below the
others, has a loose wire: section 9, the row "A disc input rests about 100
counts below the others". If there is no time for t10 at all: checks 5 and 7 of section 2.4 show
the arrival order and missing onsets too, but not the ring-down.

### 2.3 Flash `knock_collect`

**Board.** Close every other program that has the serial port
(`capture.py`, `knock_live.py`, a serial monitor): only one can have it.

Terminal 1, from `host/`, first. This starts a short check session of 70
knocks in its own directory, so that it never mixes with the dataset:

```sh
uv run collect/knock_collect.py --port /dev/ttyACM0 --person A --per-point 2 --passes 1 --out ../data/collect-check
```

On Windows the port is `COM5` or similar. The window opens and shows **NO
BOARD YET** in red until the firmware's settings line arrives.

Terminal 2, from `firmware/`:

```sh
cargo run --release -p knock-app --bin knock_collect
```

This builds, flashes, and then stays in the terminal showing the log. Leave
it open during the check session: the log has lines the serial port does not
(one line per knock with the time the accelerometers took, the reason of a
sensor fault). If you stop it with Ctrl-C, **press the black reset button
once** afterwards: the program then starts again from the beginning, as
after a power-up, and the recorder sees a new settings line and `# ready`
within a few seconds. Knock numbers start again at 1; the recorder does not
use them.

Flash again only when the firmware changed (a pull of `main` that touched
`firmware/`) or another program (`knock_live`, a bench test) has been
flashed in between. The board keeps the program in its flash memory and
starts it by itself at every power-up. That is how `knock_live` behaves; for
`knock_collect` it has not been tried. **To check it:** unplug the board's
USB cable, plug it in again, and start the recorder without flashing (only
terminal 1). The window must leave **NO BOARD YET** within 5 s (the firmware
sends its settings line every 5 s while it waits) and turn green. If it
stays red: section 9, "Window stays red"; if the port is right, flash
`knock_collect`.

Do **not** knock yet. Go through section 2.4 first.

### 2.4 First run: the checklist

These are the points of "First run: what to look at" in
[collect.md](collect.md), in the order in which you meet them. Tick each one.
"Expected" is what the firmware's design expects; where the check sessions
of 21 December 2026 showed something, it is given as "seen".

To read the firmware's status lines while the recorder runs, terminal 3, from
`host/` (the recorder writes every received line to `raw.log` at once; the
firmware sends four status lines every 5 s while it waits, and the newest
session sorts last):

```sh
grep '# status' ../data/collect-check/*/raw.log | tail -4
```

The four lines begin `# status sensors=…`, `# status acq …`, `# status fifo …`
and `# status timing …`. The meaning of every field:
[collect.md](collect.md), "Status lines".

| # | Do | Expected | If not |
|---|---|---|---|
| 1 | Read the log in terminal 2 after flashing | `=== knock_collect 0.3.0 ===`, then `I2C1 at 400000 Hz, silent while armed; …`, one line per sensor, `9 of 9 sensors ready`, then `one read of the piezo stream takes <n> us; measuring the sensors' sample periods (0.3 s), then collecting: …` with `<n>` about 1200 (seen: 1198). No line `header mode not set` and none `period measurement not used` | The second line without `silent while armed` (`I2C1 at 400000 Hz; piezo trigger …`): this is the first version, which reads the sensors while it waits. Pull `main` and flash again. Fewer than 9 sensors: press the black reset button once and read again (section 9). `<n>` above about 2500: go on, write the number down and report it |
| 2 | Look at the window and at LED2 | The window leaves **NO BOARD YET** within 5 s and shows amber **WAIT** for a second, then green **KNOCK**. Bottom row: `firmware 0.3.0  thr 60 counts  300 mg  imu 4+16 @ 400 Hz  piezo 100+1000 @ 100 kHz`. LED2 on | Stays red: wrong port, another program has the port, or the board runs another firmware (a red `bad lines` count appears in the status rows and grows). Amber for ever and LED2 off: the firmware does not arm; look for `# waiting` in `raw.log`: charger connected, or a piezo input is not quiet |
| 3 | Do not knock for a few minutes; nobody touches the plate or the table | **No knock is counted**: the count stays at 0 of 70, no "ignored" count, `grep -c 'K:' ../data/collect-check/<session>/raw.log` gives 0. This is what the silent bus is for (seen: no knock that nobody made, in the two check sessions of 21 December) | Section 9, "Knocks are counted with nobody knocking". In short: the log line of check 1 says whether the firmware is current; 50/60 Hz in the knock's `P` rows means a charger; a `K` right after every group of status lines (every 5 s) would point at the serial port |
| 4 | Still without knocking, run the `grep` above | `sensors=111111111 state=armed`; `adc_lost=0 adc_overruns=0`; `period_us=` nine values between 2430 and 2580, **not all 2500** (seen: 2472 to 2583); `proc_us` about 1100 (seen: 1120 while waiting; up to 2796 in a 5 s period that held a knock), `late_us` about 1700 (seen: up to 2617; far below 10 240), `unread_us` 10 240 to about 11 000 (seen: up to 11 119; far below 20 480), `align_us` about 500 + `copy_us` (seen: 1681 to 2617) | `adc_lost` above 0: piezo samples were lost; **stop and report the four status lines** and the log of terminal 2. A value of exactly 2500 in `period_us`: that sensor's period was not measured (`rate_rejected` counts it); note which sensor. `proc_us` near 4000 and `late_us` near 6000 are the values of the first version (18 December): check 1. `align_us` near 10 000: the restart of the piezo stream missed its moment (the log has `piezo stream restart landed … late`); report it |
| 5 | Knock once, with normal force, on the point the window asks for | LED2 goes off and comes back after about 0.85 s. Panel: `knock 1 accepted, flags ok`, `label ok: strongest I<k> …`, `piezo: … onset on all four`. In `raw.log`: `K:1,P<k>,…` with the disc nearest to the knock as `k`, then `E:1,180,1100,ok`. Terminal 2: `knock 1: triggered by P<k> at … ms; accelerometers read in <n> ms; …` with `<n>` about 270 to 290 | `DAMAGED`: see section 9. No `K` at all: the knock was below the piezo threshold; knock a little harder (there is no second trigger from the accelerometers any more). `NO ONSET on P<k>`: that disc gives a weak signal. Flags other than `ok`: section 6 |
| 6 | The `grep` again | `skips=9` (9 more per knock: every first read of a full FIFO begins with a skip frame); `resyncs=0 broken=0 overreads=0`; `frames=` the same number for all nine (143); `tail=` 11 to 13 (seen: 10 to 12); `readout_us` about 270 000 to 290 000 (seen: 271 444); `imu_short=0 top_ups=0` | `broken` above 0: windows were lost; `unusable=` and the log of terminal 2 say which sensor, and the log shows the first bytes that were not frames; report it. `resyncs` above 0 with `broken=0`: the frames were found again; note it. `frames` much smaller than the others on one sensor, or `skips` growing by more than 9 per knock: note how often. `readout_us` above about 330 000: report it (the last sensors come close to the end of their FIFOs) |
| 7 | Look at that knock: `uv run collect/kc_figures.py knock ../data/collect-check/<session>` (section 6) | Accelerometers: flat in samples −4 … −1, the first movement at sample 1 or 2 on every sensor, now and then 0 or 3. Piezos: quiet before sample 0; no burst that repeats every 3 samples anywhere in the 11 ms | A sensor whose first movement is before 0 or at +4: its window is misplaced; note its `period_us` and whether it is always the same sensor, and report it. A burst in the `P` rows: report it with the session directory |
| 8 | Knock five more times, slowly | One knock, one count. The count never jumps by two | Two for one knock: the plate rings longer than the firmware waits (`REFRACTORY`, T11). Report it |
| 9 | After ten knocks: the `grep` again | `period_us` within 10 of the values of check 4, and steady from then on (seen: changes of up to 15 from the values before the first knock, which come from a single measurement) | Write both sets of values down and report them |
| 10 | Knock once while the frame is amber, right after the target changes | `knock … ignored: too soon after the target was shown or a key was pressed`; the count does not change | It was counted: report it |
| 11 | Press `U` | The last knock is taken back; the count goes down by one and the same point is asked again | — |
| 12 | Optional: unplug one sensor's connector, knock, plug it back in, knock twice | First knock: the panel says `no data from I<k>`, flag `imu_short`. After three failed transfers to it in a row (or at once if the bus hung): flag `imu_missing` and `0` for it in `sensors=`. After plugging in, the next knock still has no data from it; from the one after it is back (`1`, and `reinits` one higher). No `# paused` line: a sensor is set up again only between two knocks | It does not come back after three knocks: reset the board |
| 13 | Optional: press Ctrl-C in terminal 2 (the log), knock once, then press the black reset button once | The recorder goes on as before and takes the knock. After the reset: amber for about a second, then green | The window goes amber and stays after Ctrl-C: the firmware stopped with its log. Press the reset button, leave terminal 2 open during sessions, and report it |

### 2.5 The whole chain once, on the short session

Finish the 70 knocks of the check session (about 3 minutes), then, terminal
3. First move every check session recorded with the first version of the
firmware out of `data/collect-check/`: their windows hold the bursts of the
sensor bus (section 9). They are the ones whose `raw.log` has the old status
fields:

```sh
grep -l visits_skipped ../data/collect-check/*/raw.log     # sessions of the first version
mkdir -p ../data/collect-old && mv ../data/collect-check/<session> ../data/collect-old/
```

Then:

```sh
uv run collect/knock_collect.py summary ../data/collect-check/*
uv run python -m locate features ../data/collect-check --out ../data/locate/check-features.npz
uv run python -m locate evaluate ../data/collect-check --out ../data/locate/check
```

Expected: `summary` lists 2 accepted knocks at each of the 35 points for the
complete session (short sessions that were stopped early are listed as
`not complete`; they do no harm);
`features` prints its counts (section 7.1); `evaluate` prints three tables
with the columns `random` and `leave-points-out` and writes 9 files. With 70
knocks the numbers mean little. The point is that the chain from the plate to
a table works **before** 525 knocks are recorded. If a command stops with an
error, keep the session directory and report the message.

You can rehearse all of section 2.5 and sections 5 to 7 at home without the
board. The simulator knocks by itself, 0.2 s after green:

```sh
uv run collect/knock_collect.py --sim --sim-auto 0.2 --per-point 2 --passes 1 --exit-at-end --out ../data/rehearsal
uv run collect/knock_collect.py summary ../data/rehearsal/*
uv run python -m locate evaluate ../data/rehearsal --out ../data/locate/rehearsal
```

**Always give `--out` to a rehearsal.** Without it a simulated session lands
in `data/collect/` beside the real ones and would be evaluated with them. A
simulated session has `person sim` in its `summary` line.

## 3. Marking the plate

The recorder asks for 35 points: the 7 × 5 test grid of the proposal (§7.1),
x ∈ {−12, −8, −4, 0, 4, 8, 12} cm, y ∈ {−8, −4, 0, 4, 8} cm, origin at the
plate centre. They are numbered 0 to 34, row by row from the row nearest the
breadboard, each row from left to right as seen from above.

![The plate from above with the 35 knock points](img/b2-guide-plate.png)

The figure is drawn from the recorder's own point list
(`kc_session.default_points()`), so it cannot differ from what the window
asks for. It is to scale; the squares for the accelerometers are symbols.

- **Sit at the breadboard edge** (y = −10 cm), so that the plate lies in
  front of you as in the figure and in the recorder's window.
- **Every point is knocked where it is drawn**, also the four that lie on
  the edge of a disc (7 on P3, 13 on P0, 21 on P2, 27 on P1: 1.4 cm from the
  disc centre, and a disc has a radius of 1.35 cm) and point 17, which is
  above I8.
- If the grid is already on the plate from the assembly, check three points
  against the table (for example 0, 17 and 34) and go on.

Marking with a ruler: measure from the left edge and from the breadboard
edge. Use a fine marker; a dot of 2 mm is enough.

| Point | x [cm] | y [cm] | From the left edge [cm] | From the breadboard edge [cm] | Cell (nearest accelerometer) |
|---|---|---|---|---|---|
| 0 | −12 | −8 | 3 | 2 | I7 |
| 1 | −8 | −8 | 7 | 2 | I7 |
| 2 | −4 | −8 | 11 | 2 | I0 |
| 3 | 0 | −8 | 15 | 2 | I0 |
| 4 | 4 | −8 | 19 | 2 | I0 |
| 5 | 8 | −8 | 23 | 2 | I1 |
| 6 | 12 | −8 | 27 | 2 | I1 |
| 7 | −12 | −4 | 3 | 6 | I7 |
| 8 | −8 | −4 | 7 | 6 | I7 |
| 9 | −4 | −4 | 11 | 6 | I0 |
| 10 | 0 | −4 | 15 | 6 | I0 |
| 11 | 4 | −4 | 19 | 6 | I0 |
| 12 | 8 | −4 | 23 | 6 | I1 |
| 13 | 12 | −4 | 27 | 6 | I1 |
| 14 | −12 | 0 | 3 | 10 | I6 |
| 15 | −8 | 0 | 7 | 10 | I6 |
| 16 | −4 | 0 | 11 | 10 | I8 |
| 17 | 0 | 0 | 15 | 10 | I8 |
| 18 | 4 | 0 | 19 | 10 | I8 |
| 19 | 8 | 0 | 23 | 10 | I2 |
| 20 | 12 | 0 | 27 | 10 | I2 |
| 21 | −12 | 4 | 3 | 14 | I5 |
| 22 | −8 | 4 | 7 | 14 | I5 |
| 23 | −4 | 4 | 11 | 14 | I4 |
| 24 | 0 | 4 | 15 | 14 | I4 |
| 25 | 4 | 4 | 19 | 14 | I4 |
| 26 | 8 | 4 | 23 | 14 | I3 |
| 27 | 12 | 4 | 27 | 14 | I3 |
| 28 | −12 | 8 | 3 | 18 | I5 |
| 29 | −8 | 8 | 7 | 18 | I5 |
| 30 | −4 | 8 | 11 | 18 | I4 |
| 31 | 0 | 8 | 15 | 18 | I4 |
| 32 | 4 | 8 | 19 | 18 | I4 |
| 33 | 8 | 8 | 23 | 18 | I3 |
| 34 | 12 | 8 | 27 | 18 | I3 |

The table is printed by `uv run collect/kc_figures.py points`; a test
compares it with this page.

**A 1:1 template to print**, as an alternative to the ruler:

- [`img/b2-guide-plate-1to1-a3.pdf`](img/b2-guide-plate-1to1-a3.pdf): one A3
  sheet;
- [`img/b2-guide-plate-1to1-a4x2.pdf`](img/b2-guide-plate-1to1-a4x2.pdf): two
  A4 sheets, the left and the right half. Each shows 1 cm beyond the line
  x = 0; lay the two dash-dotted lines on each other and tape the sheets.

Print at **100 %** ("actual size"), not "fit to page". **Check the print with
a ruler before using it:** the bar under the plate must measure 100 mm, and
the plate outline 300 mm × 200 mm. If the bar measures 97 mm, the printer
scaled the page; print again. The crosses are the knock points. Lay the sheet
on the top face with its outline on the plate's edges, breadboard edge toward
the breadboard, prick through each cross with a pin, lift the sheet and put a
marker dot on each pin mark. The printed sheets have not been tried on the
plate.

## 4. The recording plan

Every command is typed in terminal 1, from `host/`, with the firmware running
(section 2.3) and the laptop on battery. **Board:** only session 0 has been
started with the board (21 December 2026, two short tries); every command was
run with `--sim` in place of `--port /dev/ttyACM0`.

A person is a tag: `A`, `B`, `C`. **Never a name**: the tag is stored in the
dataset. Decide once who is A and who is B and keep it.

The times are estimates for about 2 s per knock. The firmware is ready for
the next knock about 0.85 s after a knock (LED2 off meanwhile: 0.3 s to read
the accelerometers, 0.4 s to send the knock, the rest to restart the piezo
stream; on 21 December `# ready` came about 0.48 s after the `K` line,
which is sent after the readout), and the target waits 1 s after it moves.
The simulator is ready again after 0.3 s, so a rehearsal is faster than a
real session.

| # | Session | Command (after `uv run collect/knock_collect.py --port /dev/ttyACM0`) | Knocks | Time | What it is for | Needed? |
|---|---|---|---|---|---|---|
| 0 | check | `--person A --tool fingertip --per-point 2 --passes 1 --out ../data/collect-check` | 70 | 3 min | Sections 2.3 to 2.5: the first test of firmware, recorder and evaluation | **Yes, first** |
| 1 | main, person A | `--person A --tool fingertip` | 525 | 20 min | The training set. Alone it gives the `random` and `leave-points-out` columns: the result the proposal's target is about (median error ≤ 2 cm on unseen points, §7.4) | **Minimum** |
| 2 | main, person B | `--person B --tool fingertip` | 525 | 20 min | The second person the proposal asks for (§7.1). Gives the `leave-person-out` column | **Minimum** if at all possible |
| 3 | soft | `--person A --set soft --force soft --per-point 5` | 175 | 7 min | Robustness: soft knocks (§7.1) | Optional |
| 4 | hard | `--person A --set hard --force hard --per-point 5` | 175 | 7 min | Robustness: hard knocks. Clearly harder than normal, not as hard as you can: t05 measured 15.2 g of the 16 g range under hard knocks | Optional |
| 5 | pen | `--person A --set pen --tool pen --force soft --per-point 5` | 175 | 7 min | Robustness: a light tap with a pen | Optional |
| 6 | knuckle | `--person A --set knuckle --tool knuckle --per-point 5` | 175 | 7 min | Robustness: another tool (if the main set is knocked with the fingertip) | Optional |
| 7 | stranger | `--person C --set stranger --per-point 5` | 175 | 7 min | Robustness: a person who is not in the main set | Optional |
| 8 | typing | `--person A --set typing --per-point 5 --note "second person typing on the same table"` | 175 | 7 min | Robustness: table activity | Optional |
| 9 | object | `--person A --set object --per-point 5 --note "a mug on the plate at (8, 4)"` | 175 | 7 min | Robustness: an object on the plate. **Last**, and take the object off afterwards | Optional |

- **For a result next week: sessions 0 and 1.** With session 2 the dataset of
  the proposal is complete. Each optional session adds one column
  `robust:<set>` to the result tables: the methods are trained on the whole
  main set and tested on that session.
- **Order.** The main sessions first, both on the same day, with nothing
  moved in between. A session that changes the plate (the object) comes last.
- **One tool and one force for the main set: the fingertip, medium force.**
  `--tool fingertip` and `--force medium` are the defaults; the table writes
  the tool out so that nobody changes it for one person only. Different tools
  inside the main set would be learned as a property of the person. The
  knuckle is session 6, a robustness set.
- **`--set main` is the default.** Every other set name is a robustness set
  for the evaluation; the name is yours to choose (letters, digits, `-`,
  `_`).
- **`--note`** is free text in `session.json`. No names in it.
- Inside a session the recorder goes over all points three times in a
  shuffled order, five knocks per visit (with `--per-point 5`: two, two and
  one). That keeps a drift during the session from being recorded as a
  property of a position. Leave it at that.
- Each session makes its own directory
  `data/collect/<date>-<time>_<set>/`. Nothing is overwritten.

## 5. During a session

![The recorder's window: the next knock counts](img/b2-guide-window-knock.png)

*The window, rendered from the simulator (`source simulation`, `firmware
sim`). With the board the bottom row reads `source /dev/ttyACM0` and
`firmware 0.3.0  thr 60 counts  300 mg`.*

The plate is drawn as you see it from the breadboard edge. The ring is the
point to knock. The number under each dot is the count of accepted knocks
there; the dot fills as they come in. The frame around the plate, the ring
and the large word have one colour:

| Colour | Word | Do |
|---|---|---|
| amber | `WAIT` | Move the finger to the ring. A knock now does not count |
| green | `KNOCK` | Knock once. A short tone sounds when it turns green |
| gray | `PAUSED`, `DONE` | Nothing counts |
| red | `NO BOARD YET`, `WRONG SETTINGS` | No settings line from the board yet; or the firmware was re-flashed with other window sizes (start a new session) |

**Which knocks count.** A knock counts for the point in the ring when the
session is not paused, the firmware has re-armed after its previous knock
(about 0.85 s), and the ring has been on that point for 1 s. Every
other knock is ignored: it is noted, it is not in the dataset, and you do not
have to do anything about it. A knock while LED2 is off (the firmware is
still busy with the previous one) does not reach the laptop at all. So:
knock, wait for green, knock. After the fifth knock the ring moves; move the
finger, wait for green.

**After every knock** read the three lines in the panel:

- `knock <n> accepted, flags ok`. Or **DAMAGED** with a reason: the knock is
  not counted and the same knock is asked again; just knock again.
- `label ok: strongest I<k> …`, or **`LABEL?`** in red.
- `piezo: no channel clipped, onset on all four`. `clipped (P<k>)` is
  expected near a disc. `NO ONSET on P<k>` now and then on a far disc is not
  a reason to stop; on most knocks it is (section 9).

![The recorder's window after a knock on the wrong mark](img/b2-guide-window-label.png)

*Simulated: the knock landed near I1 while point 14 was asked for.*

**A knock on the wrong mark.** Press **`U`** (or Backspace): the last
accepted knock is rejected and asked again. Press it again to go further
back. `LABEL?` is the recorder's hint that this may have happened: the
accelerometer with the largest peak is more than one cell from the point. It
is only a warning. On this plate the largest peak is often **not** on the
nearest sensor (in the T7 recordings in 53 of 220 knocks,
[STATUS.md](../bench/STATUS.md)), so expect `LABEL?` on correct knocks too.
Press `U` when *you* know the knock was wrong: wrong mark, two fingers, the
plate or the table bumped. Leave it when the knock was right.

| Key | Does |
|---|---|
| `U`, Backspace | Undo the last accepted knock |
| `P` | Pause; `P` again resumes. Use it before you take the hands off for anything else |
| `S` | Skip this point in this pass. `Shift`+`S`: in all passes |
| `Q`, `Esc` | Quit. Everything is saved |
| `F`, `T` | Full screen; light or dark colours |

**Stopping and going on later.** Press `Q` at any time. The program prints
the command to continue:

```sh
uv run collect/knock_collect.py --port /dev/ttyACM0 --resume ../data/collect/<session>
```

`--resume` takes the person, the set, the points and the order from the
session; give only the port. Stop and resume when the hand gets tired (a
tired hand knocks differently), when someone needs the table, or when the
firmware has to be reset. Resume on the same day and with nothing moved;
otherwise start a new session and keep the incomplete one: a session that was
stopped after a full pass still has every point.

If the program or the laptop crashes, at most the knock in progress is lost.
`--resume` reads the session from `raw.log` and `labels.jsonl`, which are
written knock by knock.

## 6. After a session

Terminal 3, from `host/`, right after each session, before the next one.

**1. The summary.**

```sh
uv run collect/knock_collect.py summary ../data/collect/<session>
```

```text
../data/rehearsal/20261217-175235_main: set main, person sim, fingertip, medium
  70 knocks in knocks.npz, 70 accepted
  point   x_cm   y_cm  accepted  rejected  damaged
      0    -12     -8         2         0        0
      1     -8     -8         2         0        0
      …
     34     12      8         2         0        0
    all                      70         0        0
  piezo clipped, of the accepted knocks: P0 0 (0.0 %)  P1 0 (0.0 %)  P2 0 (0.0 %)  P3 0 (0.0 %)
  sensors without data, of the accepted knocks: none
```

(The output of the rehearsal of section 2.5, a simulated session; the
numbers of a real one will differ.) A healthy session:

| Line | Healthy | Not healthy |
|---|---|---|
| first line | the set and the tag you meant; no `not complete` | `not complete`: resume it. `person sim`: a rehearsal, move it out of `data/collect/` |
| `accepted` | the same number at every point (15, or 5) | A point with fewer: it was skipped (`S`), or the session is not complete. Note it |
| `rejected` | a few (your `U` presses) | Many at one point: that mark is hard to hit or badly placed |
| `damaged` | 0, or one or two in a session | More: the serial link or the firmware loses lines (section 9) |
| `piezo clipped` | Some percent per disc: the knocks at the point on that disc's edge (7, 13, 21 or 27) and hard knocks. On the plate, knocks above the discs reach the ADC limits (t09 of 16 December) | Near 100 % on a disc: ordinary knocks drive it to the limit everywhere; its amplitude says little. Go on, and report the number |
| `sensors without data` | `none` | A sensor listed: it dropped out for part of the session. The methods cope, the regression gives no estimate for those knocks. Above a few percent: record the session again after fixing the sensor |

**2. The flags.** The firmware gives every knock a flag word. `summary` does
not list them; this does:

```sh
uv run python -c "import numpy as np, sys, collections; d = np.load(sys.argv[1] + '/knocks.npz'); print(collections.Counter(d['flags'][d['accepted']].tolist()))" ../data/collect/<session>
```

| Flag | Meaning | What to do |
|---|---|---|
| `ok` | Nothing to report | The usual case |
| `piezo_clip` | A piezo sample at 0 or 4095 | Expected near a disc and on hard knocks |
| `imu_clip` | An accelerometer axis at 15.5 g | A hard knock right above a module. Often on ordinary knocks: you knock too hard |
| `imu_missing`, `imu_short` | A sensor has no rows in this knock | Now and then: nothing. On the same sensor every time: that module or its connector; if it is I7 or I8 (read last) and `readout_us` is above about 330 000, the readout is too slow for their FIFOs. Report it with the status lines |
| `adc_lost` | Piezo samples were lost at some time since the previous knock (if during this knock's window, `no_piezo` as well) | **This should not happen.** Read the status lines (section 2.4, check 4) and report them with the log of terminal 2. Once in four hours was seen on 21 December |
| `fifo_overflow` | An accelerometer's FIFO held bytes that are not frames, so its samples could not be placed in time (`imu_short` as well). A full FIFO is normal and is not flagged | The firmware sets that sensor up again before the next knock (not yet tried on the board). Once: go on. On every knock: stop, section 9. Report it with `broken` and `resyncs` from the status lines and the log of terminal 2 |
| `tx_error` | A line of the knock could not be sent | Report it |
| `no_piezo` | No piezo rows | Never among the accepted knocks: the recorder counts such a knock as damaged |

**3. Single knocks.** To see what one knock looks like:

```sh
uv run collect/kc_figures.py knock ../data/collect/<session>            # the last accepted knock
uv run collect/kc_figures.py knock ../data/collect/<session> --row 12   # row 12 of knocks.npz (from 0)
```

It writes `knock-row<N>.png` into the session directory (`--out FILE` for
another place):

![One knock: four piezo channels and nine accelerometers](img/b2-guide-knock.png)

*A simulated knock: it shows the layout of the plot, not how the plate
answers.*

Look at three or four knocks of the first real session: one near a disc, one
at the centre (row numbers: the `summary` table and `point_id` in
`knocks.npz`; or simply the last knock right after knocking it).

- **Left, the piezo channels.** Quiet before the dashed onset line; the disc
  nearest to the knock has the earliest onset, a little before 0; the others
  follow within about 1 ms. A flat top at 0 or 4095 is clipping. A trace that
  already moves at the left end of the window means the window starts too
  late (section 9).
- **Right, the accelerometers**, placed as on the plate. Flat before 0, a
  peak within a few samples after 0. The largest peak (orange) should be
  near the knock, with the caveat of section 5.

(`kc_view.py` in `host/collect/` is the drawing code of the recorder's
window, not a viewer for recorded knocks.)

## 7. Evaluation

Terminal 3, from `host/`. Nothing here needs the board. The examples below
come from **synthetic** sessions (`uv run python -m locate synth --out
../data/collect-synthetic`): they show what the outputs look like. They are
not results.

### 7.1 First: the feature summary

```sh
uv run python -m locate features ../data/collect --out ../data/locate/features.npz
```

Give session directories, or one directory that holds them. Output on the
synthetic sessions (shortened to one line per entry):

```text
945 knocks from 6 sessions
SYNTHETIC DATA: at least one session was generated, simulated or replayed, not recorded from the board. It proves the code, not the method.
{
 "knocks": 945,
 "sensor_missing":   [0, 0, 0, 0, 0, 0, 0, 0, 0],
 "sensor_saturated": [0, 0, 0, 0, 2, 0, 1, 0, 1],
 "piezo_no_onset":   [0, 0, 0, 0],
 "piezo_clipped":    [22, 22, 21, 18],
 "knocks_with_4_onsets": 945,
 "knocks_with_3_onsets": 0
}
```

| Entry | Meaning | Look for |
|---|---|---|
| `sensor_missing` | Knocks without data from I0…I8 | zeros |
| `sensor_saturated` | Knocks with an axis of that sensor at 15.5 g | a few, in the `hard` set |
| `piezo_no_onset` | Knocks in which P0…P3 has no onset | **small against the number of knocks.** This is the number that decides whether method 2c can work |
| `piezo_clipped` | Knocks in which P0…P3 reaches 0 or 4095 | as in `summary` |
| `knocks_with_4_onsets`, `…_3_onsets` | Knocks that 2c can place with, and without, a spare disc | their sum close to `knocks` |

The line `SYNTHETIC DATA` must **not** appear for recorded sessions.

### 7.2 Then: all methods on all splits

```sh
uv run python -m locate evaluate ../data/collect --out ../data/locate/<run>
```

Choose a new `<run>` name for each try, for example `2026-12-22_raw`. It
takes about a minute for 1000 knocks, prints the tables and writes them to
the `--out` directory.

**`results.md`: three tables**, one row per method, one column per split.
The first one, from the synthetic sessions, with some rows and columns left
out (**synthetic, not a result**):

```text
| method   | random             | leave-points-out   | leave-person-out   | robust:hard        | …
| floor    | 3.33 / 3.03 / 4.81 | 3.33 / 3.03 / 4.81 | 3.33 / 3.03 / 4.81 | 3.33 / 3.03 / 4.81 |
| b1       | 3.33 / 3.11 / 4.81 | 3.33 / 3.11 / 4.81 | 3.33 / 3.11 / 4.81 | 3.33 / 3.07 / 4.81 |
| 2a       | 2.24 / 2.15 / 3.27 | 2.25 / 2.14 / 3.28 | 2.25 / 2.14 / 3.28 | 2.30 / 2.12 / 3.21 |
| 2c       | 0.51 / 0.57 / 0.99 | 0.50 / 0.57 / 1.00 | 0.50 / 0.57 / 0.99 | 0.40 / 0.46 / 0.81 |
| 2d-knn   | 0.97 / 0.93 / 1.49 | 2.50 / 2.31 / 4.04 | 0.91 / 0.90 / 1.53 | 1.02 / 1.03 / 1.70 |
```

- Each cell is the error in cm: **median / mean / 90th percentile**.
- **The column to read first is `leave-points-out`**: the test knocks are at
  points the method never saw. The proposal's target is a median of 2 cm or
  less there. `random` has seen every point; a method that is good only
  there has learned the 35 points by heart (the k-NN row above shows that
  pattern).
- `floor` is a perfect zone classifier and `b1` is Benchmark 1; both answer
  with a cell centre. A method must be clearly below them (3.33 cm median on
  this grid) to be worth anything.
- `leave-person-out` needs two persons in the main set; `robust:<set>` needs
  that set. What cannot be formed is listed under "Splits not formed".
- **Read the third table with the first**: "Knocks without an estimate, %".
  A method that answers only the easy knocks looks good in the first table.
  The second table is the zone accuracy derived from the estimates.
- A section "Failures" at the end lists methods that raised an error.

**The figures**, three per split. Open the `leave-points-out` ones first.

![Mean error at each knock point, one panel per method](img/b2-guide-eval-heatmap.png)

*`heatmap_<split>.png`, **synthetic, not a result**.* One square per knock
point, one panel per method, one colour scale: dark is a large mean error.
Look for *where* a method is poor: at the edges, near the feet, far from the
discs. An empty square with a cross has no estimate.

![Share of knocks with at most a given error](img/b2-guide-eval-cdf.png)

*`cdf_<split>.png`, **synthetic, not a result**.* The share of knocks (y)
with at most that error (x). Further left and higher is better. The vertical
line is the 2 cm target: where a curve crosses it is the share of knocks
within 2 cm. The grey steps are `floor` and `b1`. A curve that ends below
100 % has knocks without an estimate.

![Every estimate as a dot, with a line from each knock point to the mean of its estimates](img/b2-guide-eval-scatter.png)

*`scatter_<split>.png`, **synthetic, not a result**.* Black squares are the
knock points, blue dots the estimates, the line goes from a point to the mean
of its estimates. A long line is a bias: the method puts that point somewhere
else, every time. A wide cloud with a short line is scatter.

**`results.json`** holds the same numbers and what each method fitted. Worth
reading on the first real run: `splits → leave-points-out → methods → 2c →
folds`, the entries `v_eff_m_s` (the fitted wave speed; compare with t10's)
and `residual_us`. `predictions.npz` holds every estimate.

### 7.3 Options to try

Change one option, give a new `--out`, compare the `leave-points-out`
column. For a quick comparison of the arrival times only, add
`--methods floor,2c --no-plots` (a few seconds).

| When | Try | What it does |
|---|---|---|
| `piezo_no_onset` is large | `--onset-k-sigma 6 --onset-min-counts 4` | A lower onset threshold (default 8 σ, at least 6 counts). Finds weaker arrivals, and more false ones. Look at single knocks (section 6) to see which |
| Onsets look late or scattered; 2c is poor although onsets are found | `--band 2000 8000` | Band-pass before the onset search: the band of the proposal. Off by default |
| The same | `--times xcorr` | Arrival-time differences from cross-correlation of the channels in place of threshold onsets |
| The first channel's onsets pile up at −500 µs | nothing on the laptop | The onset lies before the guard. `--onset-guard` cannot be raised above 50 with the 100 pre-trigger samples the firmware records: the window itself is too short. Report it (section 9) |
| A piezo channel clips in most knocks | nothing to change | The onset lies before the clipping, so 2c is not affected. The regression (2d) takes a clipped peak as a lower bound and is told that it is clipped. Report the share |
| Gains from T7 exist | `--gains c0,c1,…,c8` | Scales the accelerometer amplitudes. The T7 of 16 December missed its criterion, so leave it out for now; the row `2b+gains` shows what a calibration would be worth |
| Some knocks were rejected by mistake | `--include-rejected` | Also uses knocks with `accepted` False. Not for a reported result |

All options, the methods and the splits: [benchmark2.md](benchmark2.md).

## 8. What to bring back

**Keep, per session, the whole directory** `data/collect/<session>/`:

| File | Size (simulated session) | Why |
|---|---|---|
| `raw.log` | about 5 MB per 100 knocks | Every line the board sent. Everything else can be built again from it and `labels.jsonl` |
| `labels.jsonl` | small | Which knock was taken for which point; the undos |
| `session.json` | small | Person tag, set, tool, force, note, points, order |
| `knocks.npz` | under 1 MB per 100 knocks | The arrays the evaluation reads |

Also keep: the check session (`data/collect-check/`), the t10 files in
`data/bench/` and the t10 log, the output directories of `locate evaluate`
that you looked at, and the `knock-row*.png` files.

**Write down** (a text file beside the sessions is enough): the date; which
session directory is which row of the plan; the firmware's settings line
(bottom row of the window); the four status lines of section 2.4 (check 4 and check 6); t10's
wave speed and ring-down; anything that was moved, re-plugged or reset, and
between which sessions; anything on this page that did not behave as written.

**Do not commit:**

- `data/`. It is git-ignored; keep it that way. Do not copy sessions into
  `docs/`.
- The outputs of `locate evaluate` as they are. `results.md` and
  `results.json` hold the session directory names (date, time, set) and the
  person tags. Give `--out` a place under `data/`, as on this page.
- A log saved with `tee`: pipe standard output only (no `2>&1`), or the
  build lines with paths of your machine end up in the file
  ([results/README.md](../bench/results/README.md)).
- Names, anywhere: not in `--note`, not in a set name, not in a file name.

**Send to the person who analyses:** one archive of `data/collect/` (about
30 MB per main session before compression), the check session, the t10 files and your notes.
From the top of the repository:

```sh
tar czf knock-sessions.tar.gz data/collect data/collect-check data/bench
```

The tables can be made again from these on any machine; the evaluation
outputs need not travel.

## 9. Troubleshooting

"Report" means: note the symptom, keep the session directory, and send the
lines named here to the person who maintains the firmware.

| Symptom | Likely cause | What to do |
|---|---|---|
| The log says fewer than `9 of 9 sensors ready` (seen once on this plate: only two sensors found at a start-up; [STATUS.md](../bench/STATUS.md), notes on the sensor bus) | The sensor bus did not come up cleanly at power-on | Press the black reset button. That cured it the one time it was seen. If it stays: run [t02](../bench/tests/t02_mux_scan.md); a sensor that is still missing has a loose connector. A module that dropped to SPI needs the power removed, not a reset |
| Window stays red, `NO BOARD YET` | Wrong port; another program has the port; the board runs `knock_live` or a bench test | Close other serial programs. If a red `bad lines` count appears and grows, lines arrive but are not `knock_collect`'s: flash it (section 2.3) |
| Window stays amber, LED2 off, `# waiting: …` in `raw.log` | The piezo inputs are not quiet: charger connected, or something touches the plate or a wire | Unplug the charger. Hands off the plate. Then check the piezo wiring with [t09](../bench/tests/t09_piezo_dc.md) |
| Knocks are counted with nobody knocking, `K:…,P<k>`, mostly from one disc, every few seconds, while t09 and t10 are clean on the same plate | **Traffic on the sensor bus while the firmware waits.** The first version of `knock_collect` read an accelerometer FIFO every 10 ms while armed; each read put a burst on all four piezo inputs (a pattern that repeats every 3 samples, single samples 90 to 190 counts off), and P2 fired on it (18 December 2026). Fixed by pull request #49: the bus is now silent while armed ([collect.md](collect.md), "Why the sensor bus is silent while armed") | Check that the board runs the present firmware: the second line of the log in terminal 2 is `I2C1 at 400000 Hz, silent while armed; …`, and `raw.log` has `# status fifo` lines, not `visits_skipped`. If not: pull `main` and flash (section 2.3). If it is current and false knocks go on: the rows below; then report the knock's `P` rows (`kc_figures.py knock`) with the session directory |
| Knocks are counted with nobody knocking; `K:…,P<k>`; the firmware is current | Charger hum. Or a disturbance three or more samples wide on that input. The known one-sample spikes on A0, A1 and A3 (source unknown, up to about 90 counts on the plate) do not trigger: the trigger asks for three samples in a row | Run on battery. Nobody leaning on the table. If it goes on: run t09 and report its spike lines |
| A disc input rests about 100 counts below the others (about 1810 against 1895 to 1920 in t10 of 18 December), shows small rectangular steps, and its disc is **never first** in t10's `order` and mostly last | A loose jumper wire on that input (seen on P2 on 18 December 2026; after it was reconnected, t10 was right). **t09 passed on that input** (16 December: 1800.5 counts, inside its limit, normal RMS), so t09 alone does not clear an input | Press the jumper wires of that disc's input home or replace them, then run t10 again (file 1: three knocks beside each disc). Record nothing until that disc is first when knocked beside it |
| A knock gives no `K:` at all: LED2 stays on, nothing is counted | The knock stayed below the piezo trigger (60 counts for 3 samples) on every disc. There is no second trigger from the accelerometers any more | Knock a little harder. If ordinary knocks are missed: report it (the threshold) |
| `DAMAGED` now and then, other reasons | A line was lost or garbled on the serial link | Knock again; nothing else. Many: another USB port or cable, no hub. Report the count |
| One knock gives two counts | The plate rings longer than `REFRACTORY` (300 ms) | Undo the extra one with `U`. Report it: the value is set from T11 |
| `piezo: … clipped (P<k>)` at points 7, 13, 21, 27 and on hard knocks | Expected: these points lie on the edge of a disc (1.4 cm from its centre), and the inputs reach the ADC limits there (t09 on the plate) | Nothing. Knock them like every other point |
| `clipped` on most knocks everywhere | Ordinary knocks drive the inputs to the limit | Knock with medium force, not hard. Record anyway and report the share from `summary`; the fallback (a capacitor across each disc) is a hardware change |
| `NO ONSET on P<k>`, always the same disc | That disc gives a weak signal: glue joint, cracked disc, a wire | Tap above each disc and compare the peaks in `kc_figures.py knock`. Report it before recording the main set |
| `NO ONSET` on far discs for soft knocks | The far signal stays under the onset threshold | Expected in the `soft` set. Section 7.3, first row |
| A piezo trace already moves at the left end of the window; onsets at or after 0 on the nearest disc, or missing | The signal needs more than 0.5 ms to 1 ms to rise to the trigger level: the window starts too late | Knock harder or with the knuckle. If it stays: **stop recording and report it**; the 1 ms and the guard are constants in the firmware and have to grow together |
| `LABEL?` on knocks that were right | The largest peak is not on the nearest sensor; common on this plate | Leave the knock. Use `U` only when the knock was really wrong (section 5) |
| `LABEL?` on every knock, always pointing to the mirrored side | You sit at the wrong edge, or the plate is turned | Sit at the breadboard edge: point 0 is near left |
| `no data from I<k>`; flag `imu_short` or `imu_missing` | That sensor does not answer: connector, or a knock reset it | Knock on. The firmware probes it and sets it up again between two knocks (no `# paused` line): the knock after it answers again still lacks it, the one after has it. If it stays away (the window says `no data from I<k> in <n> knocks in a row` from the third on): pause (`P`), reset the board, resume; if that does not help, unplug the board and plug it in again. Do not record on: two sessions of 24 December have no I5. Often: a contact that opens under shock; note which sensor |
| Window goes amber for a moment outside a knock, `# paused adc_lost` in `raw.log` | Piezo samples were lost while armed; knocks until the next `# ready` are not recorded | Wait for green. More than once in a session: report the four status lines and the log of terminal 2 |
| `adc_lost` or `fifo_overflow` in the flags; `adc_lost` or `broken` above 0 in the status lines | `adc_lost`: the reader of the piezo stream fell behind. `broken`: a sensor's FIFO readout held bytes that are not frames and could not be placed in time; `unusable=` at the end of that line shows a `1` for the sensor (I0 first) | `broken` went up once and `unusable=000000000`: the firmware set the sensor up again and it works; go on and report it later. (Tested on the board on 24 December 2026 with a provoked fault.) `broken` grows with every knock, or `adc_lost`: **stop and report** the four status lines and the log of terminal 2 |
| `# restarted by the watchdog` in `raw.log`; knock numbers start again at 1 | The firmware hung for 2 s and was reset | The session goes on (the recorder does not use the knock numbers). Report it with the log of terminal 2 |
| `WRONG SETTINGS` in red after `--resume` | The firmware was re-flashed with other window sizes | Quit and start a new session. All sessions of one dataset need the same window sizes |
| `locate …` stops with `error: …` naming a session and an array | That session is not in dataset format 1, or sessions with different window sizes are mixed | Read the message; leave that session out. `uv run collect/knock_collect.py rebuild <session>` builds `knocks.npz` again from `raw.log` and `labels.jsonl` |
| `SYNTHETIC DATA` in the output for your sessions | At least one of the sessions is synthetic, or a rehearsal with the simulator or a replay | Give `../data/collect`, not `../data/collect-synthetic`; move rehearsals out of `data/collect/` (next row) |
| A session with `person sim` or `person replay` in `data/collect/` | A rehearsal was run without `--out` | Move that directory out of `data/collect/` |

## The figures of this page

Every figure is made by `host/collect/kc_figures.py`; none is drawn by hand.
From `host/`:

```sh
uv run collect/kc_figures.py guide                      # all of them, into docs/app/img/ (about a minute)
uv run collect/kc_figures.py guide --only plate,print   # some: overview, plate, print, window, knock, eval
uv run collect/kc_figures.py points                     # the table of section 3
```

| File in `img/` | Made from |
|---|---|
| `b2-guide-overview.png` | drawn by the script |
| `b2-guide-plate.png`, `b2-guide-plate-1to1-a3.pdf`, `b2-guide-plate-1to1-a4x2.pdf` | the recorder's point list and the plate geometry of `host/live` and `host/bench` |
| `b2-guide-window-knock.png`, `b2-guide-window-label.png` | the recorder's window, drawn without a display and fed by the simulated firmware |
| `b2-guide-knock.png` | the first knock of that simulated session |
| `b2-guide-eval-heatmap.png`, `-cdf.png`, `-scatter.png` | `locate synth` and `locate evaluate`: **synthetic** |
