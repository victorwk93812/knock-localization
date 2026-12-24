# Collection mode on the laptop

`knock_collect.py` guides a person through a recording session for the
dataset of Benchmark 2 (proposal §6, §7.1): it shows where to knock and when,
takes every knock the `knock_collect` firmware sends (the raw accelerometer
and piezo windows), labels it with the position that was asked for, checks
it, and stores it in the dataset format below.

It runs **without the board** too: `--sim` makes up a `knock_collect` stream,
`--replay` plays the lines of a recorded `raw.log`.

All commands are run from `host/`, after `uv sync` once.

```sh
cd host
uv sync
uv run collect/knock_collect.py --sim                  # a window; Space knocks at the target
```

## A session

```sh
uv run collect/knock_collect.py --port /dev/ttyACM0 --person A --tool fingertip   # the main set: 35 points x 15 knocks
uv run collect/knock_collect.py --port /dev/ttyACM0 --person B --tool fingertip   # the main set, second person: same tool and force
uv run collect/knock_collect.py --port /dev/ttyACM0 --person A --set knuckle --tool knuckle --per-point 5
uv run collect/knock_collect.py --port /dev/ttyACM0 --person A --set soft --force soft --per-point 5
uv run collect/knock_collect.py --port /dev/ttyACM0 --person A --set object --note "a mug on the plate at (8, 4)"
uv run collect/knock_collect.py --port /dev/ttyACM0 --resume ../data/collect/20261215-141500_main
```

Only one program can have the serial port: close `capture.py`, `knock_live.py`
and other serial monitors first.

Every person of the main set knocks with the same tool and force (the
defaults, `fingertip` and `medium`); otherwise the evaluation learns the
tool as a property of the person. Another tool is a robustness set of its
own, as in the third line. The order of the sessions, the time each takes
and the checks before the first one:
[`docs/app/benchmark2-guide.md`](../../docs/app/benchmark2-guide.md).

| Option | Meaning |
|---|---|
| `--person TAG` | Who knocks: a tag such as `A` or `B`. **Never a real name**; the tag is stored in the dataset. Needed with `--port` |
| `--set NAME` | Name of the set, part of the directory name. `main` (default) or a robustness set: `soft`, `hard`, `pen`, `object`, `stranger`, `typing`, … |
| `--tool`, `--force`, `--note` | What knocks (`fingertip`, `knuckle`, `pen`, …), how hard (`soft`, `medium`, `hard`), free text. Stored in `session.json` |
| `--points FILE` | Another list of points: CSV `id,x_cm,y_cm` (cm, origin at the plate centre). Default: the 7 × 5 test grid |
| `--per-point N` | Knocks per point (default 15) |
| `--order`, `--passes`, `--seed` | See *Order* below |
| `--settle S` | Knocks within S seconds after the target changes or a key is pressed are ignored (default 1) |
| `--label-cells C` | The label check warns when the strongest sensor is more than C cell spacings from the target (default 1) |
| `--resume DIR` | Continue the session in `DIR` where it stopped |
| `--out DIR` | Where session directories are made (default `data/collect` at the top of the repository; `data/` is git-ignored) |
| `--no-window` | Text only, see below |
| `--no-sound`, `--dark`, `--fullscreen`, `--size WxH` | The window |

### The window

The plate is drawn as seen from above, with the breadboard edge (y = −10 cm)
at the bottom. Every point is a dot with the number of accepted knocks under
it; it fills up as its knocks come in. The squares are the accelerometers,
the circles the piezo discs.

**When to knock.** The frame around the plate, the ring on the target and
the large word beside the plate have one colour:

| Colour | Word | Meaning |
|---|---|---|
| amber | `WAIT` | Move the hand to the ring. The target has just changed, or the firmware is not armed yet; a knock now is ignored |
| green | `KNOCK` | The next knock counts for the point in the ring. A short tone sounds when it turns green |
| gray | `PAUSED`, `DONE` | Knocks are ignored |
| red | `NO BOARD YET`, `WRONG SETTINGS` | No settings line has come from the board yet; or the firmware's window sizes are not those of this session (after a re-flash: start a new session) |

Green is used for nothing else in the window.

After every knock the panel shows:

- **accepted** with the firmware's flags, or **DAMAGED** with the reason (the
  knock is not counted; knock again);
- the **label check**: the accelerometer with the largest peak of
  |a − baseline| (baseline = mean of the pre-trigger samples) and how far it
  is from the target, in cell spacings (10 cm along x, 6.67 cm along y; the
  larger of the two). More than one: `LABEL?` in red. It is a warning only;
  if the knock was on the wrong mark, press `U`;
- **piezo**: how many channels are clipped (a sample at 0 or 4095), and
  whether an onset was found on all four (the rule of `bench/capture.py`:
  three samples in a row beyond max(8 σ, 6 counts)).

| Key | Does |
|---|---|
| `U` or `Backspace` | Undo: the most recent accepted knock is rejected and asked for again (press again to go further back) |
| `S` | Skip the point in this pass |
| `Shift`+`S` | Skip the point in all passes that are left |
| `P` | Pause and resume |
| `Q`, `Esc` | Quit. Everything is saved; continue with `--resume DIR` |
| `F` or `F11`, `T` | Full screen; light and dark colours |
| `Space`, `Enter` (with `--sim`) | A knock near the target |
| mouse click (with `--sim`) | A knock where the mouse points (try the label check) |
| `D` (with `--sim`) | A knock that the link damages |

### Without a window

`--no-window` prints the same prompts and takes typed commands, each followed
by Enter: `u` undo, `s` skip in this pass, `S` skip in all passes, `p`
pause/resume, `q` quit; with `--sim` also `k` (a knock at the target),
`k X Y` (a knock at X, Y cm) and `d` (a damaged knock). `>>> knock now` is
printed when the next knock counts.

### Which knocks count

A knock is taken for the point that is shown if, when its first line arrives,
the session is not paused, the firmware has said `# ready` (or sent its
settings line, which it does only while idle) since its last knock, and the
target has been shown for `--settle` seconds. Any other knock (the hand
brushing the plate on its way to the next mark, a key press shaking the
table) is ignored: it is in `raw.log`, noted in the journal, and not in
`knocks.npz`.

A knock is **damaged** when a line inside it does not parse, when its rows do
not match the counts of its `E:` line, when the `K:` or `E:` line never came,
or when its piezo window is not complete. It does not count; the session goes
on and asks for the knock again.

### Order

Default: **3 passes; in each pass every point once, in a shuffled order, a
third of its knocks (5 of 15) in a row.** The seed is taken from the clock
unless `--seed` is given, and is saved with the order itself.

- With all 15 knocks of a point in a row, anything that drifts during a
  session (temperature, the plate settling on its supports, a hand that gets
  tired or more careful) would be recorded as a property of the position.
  Three visits spread every point over the whole session, and the shuffle
  keeps the same neighbours from always following each other.
- One knock per visit would spread best, but costs 525 hand movements, each
  one a chance to hit the wrong mark. Five in a row let the hand settle on
  the mark: 105 movements.
- A session cut short after a pass still has every point.

`--passes N` changes the number of passes (`--passes 15` gives one knock per
visit, `--passes 1` one shuffled round); `--order sequential` asks for all
knocks of a point at once, in the order of the point list.

### Rehearsing without the board

```sh
uv run collect/knock_collect.py --sim                                   # keys and mouse make the knocks
uv run collect/knock_collect.py --sim --sim-auto 0.2 --per-point 3      # knocks by itself, 0.2 s after green
uv run collect/knock_collect.py --sim --sim-damage 0.1                  # one knock in ten is damaged on the link
uv run collect/knock_collect.py --sim --no-window                       # type k and Enter
uv run collect/knock_collect.py --replay ../data/collect/<session>/raw.log --exit-at-end
```

The simulated windows are plausible, not physical: accelerometer peaks that
fall with the distance from the knock, piezo bursts that start
distance / 300 m/s after it. The simulator sends no `# status` lines, and it
is ready for the next knock 0.3 s after one, where the firmware needs about
0.85 s ([`docs/app/collect.md`](../../docs/app/collect.md)), so a rehearsal
runs faster than a session at the plate. `--replay` plays the lines with their recorded
timing into a **new** session; the labels of that session are the points this
run asks for, so it is a rehearsal of the program, not a way to label an old
recording (for that there is `rebuild`).

## Input: the firmware's lines

Serial, 921 600 baud, text lines ending in `\n` (`kc_protocol.py`):

```
# knock_collect <version> thr_counts=<u> thr_mg=<f> imu_pre=<u> imu_post=<u> imu_hz=400 piezo_pre=<u> piezo_post=<u> piezo_hz=100000
        Settings. At start-up and again every 5 s while idle.
# status <free text>
        Four lines after every settings line (the firmware's counters and
        times); stored, not interpreted. Fields may be added at the end.
# ready
        The firmware is armed again.
K:<n>,<src>,<t_ms>
        Knock n (from 1) begins. src = P0..P3, the piezo channel that fired.
        t_ms = MCU time. (I0..I8, an accelerometer as the source, is part of
        the format and still parsed; the present firmware does not send it.)
I:<sensor>,<sample>,<t_us>,<x_mg>,<y_mg>,<z_mg>
        sensor 0..8; sample -imu_pre .. imu_post-1; t_us = sample time relative
        to the trigger in microseconds (signed); x/y/z in mg, integers, gravity
        included. A sensor with no complete window has no rows.
P:<sample>,<a0>,<a1>,<a2>,<a3>
        ADC counts 0..4095; sample -piezo_pre .. piezo_post-1; 10 us per
        sample; channel k is sampled 2.5 us x k after channel 0.
E:<n>,<imu_rows>,<piezo_rows>,<flags>
        Knock n complete; row counts as sent; flags = ok or words joined by +.
```

The window sizes are taken from the settings line. Other `#` lines are logged
and ignored. The parser never raises: whatever is not exactly one of these
lines is a bad line, counted in the status row.

## Output: dataset format, version 1

One directory per session, `data/collect/<YYYYMMDD-HHMMSS>_<set>/`:

| File | Content |
|---|---|
| `raw.log` | Every received line with its host time, in the format of `host/live`: `seconds<TAB>source<TAB>line`, remarks start with `##` |
| `labels.jsonl` | The label journal: what happened, one JSON object per line, written and synced to the disk at once |
| `session.json` | The session: see below |
| `knocks.npz` | The arrays: see below. Rewritten whenever the target changes and on quit |

### `knocks.npz`

`numpy.savez_compressed`, N knocks in session order (S = imu_pre + imu_post,
W = piezo_pre + piezo_post):

| Key | Shape, dtype | Meaning |
|---|---|---|
| `xy_cm` | (N, 2) float32 | Label: knock position in cm, origin at the plate centre, x along the 30 cm edge |
| `point_id` | (N,) int16 | Index into the session's point list (`session.json`, `points[i].index`); −1 = free position (not produced by this program yet) |
| `knock_n` | (N,) int32 | The firmware's knock number |
| `t_ms` | (N,) int64 | MCU time of the trigger |
| `src` | (N,) `<U2` | `P0`…`P3`. (A knock with an accelerometer as its source, `I0`…`I8`, which only the first firmware version sent, has no piezo rows and is never stored) |
| `imu_mg` | (N, 9, S, 3) float32 | Raw samples; NaN for a missing sensor |
| `imu_t_us` | (N, 9, S) float32 | Sample times relative to the trigger; NaN if missing |
| `piezo` | (N, W, 4) int16 | ADC counts |
| `flags` | (N,) `<U64` | The `E:` flags (empty if the `E:` line was lost) |
| `accepted` | (N,) bool | False = rejected by the person (undo) or damaged |
| `host_time` | (N,) float64 | Host epoch seconds at the `K:` line |
| `imu_pre`, `imu_post`, `piezo_pre`, `piezo_post`, `format_version` | 0-d int32 | From the settings line; 1 |
| `imu_hz`, `piezo_hz` | 0-d float64 | From the settings line |

Sample index *i* of a window is sample number *i* − pre: the trigger is at
index `imu_pre` (`piezo_pre`). Use only the rows with `accepted`; the others
are kept for diagnosis. A rejected knock is whole. A damaged knock is in the
file only if its arrays could be filled: it has its `K:` line and every piezo
sample (int16 has no value for "missing"); accelerometer samples that did not
arrive are NaN. A knock damaged beyond that, and every ignored knock, is only
in `raw.log`.

### `session.json`

`format_version` (1); `started` (local time) and `started_epoch`; `set`;
`person` (a tag, never a name); `tool`; `force`; `note`; `source`;
`settings` (the settings line parsed) and `settings_line`; `points` (a list
of `index`, `id`, `x_cm`, `y_cm`); `order` (`mode`, `passes`, `per_point`,
`seed`, and `visits`, the order that was used: one `[pass, point index,
knocks]` per visit); `counts` (`accepted`, `rejected`, `damaged`, `stored`,
`wanted`, `ignored`, `bad_lines`, `accepted_per_point`, …);
`skipped_visits`; `complete`; `resumed` (when the session was continued).

The default grid is numbered row by row from the row nearest the breadboard,
each row from left to right as seen from above: point 0 is (−12, −8), point 6
(12, −8), point 34 (12, 8).

### `labels.jsonl`

| `ev` | Fields | Meaning |
|---|---|---|
| `started`, `resumed`, `closed` | `host_time`, … | The program started, continued, ended the session |
| `knock` | `log_line`, `knock_n`, `visit`, `point`, `x_cm`, `y_cm`, `host_time`, `status` (`accepted` or `damaged`), `stored`, `reason` | A knock that was taken for the session, and its label |
| `undo` | `log_line` | That knock is rejected |
| `skip` | `visits`, `point` | Visits (indices into `order.visits`) that are not asked for |
| `ignored` | `log_line`, `why` | A knock that did not count (paused, before `# ready`, too soon) |
| `pause`, `resume` | `host_time` | |

`log_line` is the index of the knock's first line among the entries of
`raw.log` (remark lines not counted). The firmware's knock number is not used
to find a knock again: it starts from 1 when the board restarts.

## Rebuild and summary

`raw.log` and `labels.jsonl` are written before anything else and are enough
to build `knocks.npz` again. After a crash (or a pulled plug) at most the
knock in progress is lost:

```sh
uv run collect/knock_collect.py rebuild ../data/collect/<session>      # writes knocks.npz, updates the counts in session.json
uv run collect/knock_collect.py --port /dev/ttyACM0 --resume ../data/collect/<session>   # and go on
```

`--resume` itself reads the session from those two files, not from
`knocks.npz`, so a rebuild before it is not needed.

```sh
uv run collect/knock_collect.py summary ../data/collect/<session> [<session> ...]
```

prints, per session, the knocks per point accepted / rejected / damaged, the
share of accepted knocks in which each piezo channel is clipped, and the
sensors that were missing.

## Reading a session

```python
import json, numpy as np
d = np.load("data/collect/<session>/knocks.npz")
ok = d["accepted"]
xy, imu, piezo = d["xy_cm"][ok], d["imu_mg"][ok], d["piezo"][ok]
pre = int(d["imu_pre"])
baseline = imu[:, :, :pre].mean(axis=2, keepdims=True)
peak = np.linalg.norm(imu - baseline, axis=3).max(axis=2)        # (n, 9) mg; NaN = sensor missing
person = json.load(open("data/collect/<session>/session.json"))["person"]
```

## Files

| File | Content |
|---|---|
| `knock_collect.py` | The command line, the window's loop, the terminal mode |
| `kc_protocol.py` | The firmware's lines → events → knocks (pure) |
| `kc_session.py` | The session: points, order, which knocks count, undo, skip, pause |
| `kc_store.py` | The files: `raw.log`, the journal, `knocks.npz`, rebuild |
| `kc_checks.py` | Label check, piezo clipping and onsets |
| `kc_sim.py` | The simulated firmware, and damage as on the serial link |
| `kc_view.py` | Drawing of the window |
| `kc_summary.py` | `summary` |
| `kc_figures.py` | Not part of the recorder: a plot of one recorded knock (`kc_figures.py knock <session>`), and the figures of the step-by-step guide [`docs/app/benchmark2-guide.md`](../../docs/app/benchmark2-guide.md) |
| `kc_paths.py` | Makes `host/live` and `host/bench` importable; where the data goes |

The serial reader, the log format, the colours and status rows, the plate
layout and the onset rule are imported from `host/live` and `host/bench`.

Tests: `uv run pytest` in `host/` (`tests/test_collect_*.py`), headless, no
port.
