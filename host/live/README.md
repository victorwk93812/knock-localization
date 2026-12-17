# Benchmark 1 on the laptop

Two programs for the lines the board sends in live mode (`HIT:<zone>` and
`FEAT:...`, proposal §4.4 and §5):

| Program | What it does |
|---|---|
| `knock_live.py` | The display: an avatar that performs one of nine actions, a 3 × 3 plate map that shows the zone that was hit, and one bar per sensor with the last amplitudes |
| `evaluate.py` | The accuracy number: a guided session ("knock zone k"), then accuracy, share of `?` and the confusion matrix |

Both run **without the board**: from the keyboard (`--sim`) or from a logged
session (`--replay`).

## Put the program on the board first

The laptop programs only read what the board sends, so `knock_live` must be on
the board. From `firmware/`, with the ST-LINK USB cable connected:

```sh
cd firmware
cargo run --release -p knock-app --bin knock_live
```

This builds and flashes, then stays in the terminal showing the log. Stop it
with `Ctrl+C` once the log appears; the board keeps running, and it starts the
program again by itself at every power-up. The settings (threshold, `RATIO`,
gains) are constants in `firmware/knock-app/src/config.rs`, and the zone
feature is chosen by the command (add `--features early-rms` for the early
RMS in place of the peak), so a change needs this command again. Details: [`docs/app/benchmark1.md`](../../docs/app/benchmark1.md).

To check what is on the board, look at the first line it sends after a reset
(the black button); `evaluate.py` stores it under `settings` in its JSON file:

```text
# knock_live 0.2.0 thr_mg=300.0 ratio=1.05 gains=1.0890,...,1.2120 feature=peak
```

## The laptop side

All commands are run from `host/`, after `uv sync` once. The window is drawn
with pygame-ce, the community edition of pygame (it has ready-made packages for
current Python versions); in the code it is still `import pygame`. Do not
install plain `pygame` beside it: the two cannot share an environment.

```sh
cd host
uv sync
uv run live/knock_live.py --sim          # a window; press 1-9
```

## The display

```sh
uv run live/knock_live.py --port /dev/ttyACM0          # the board (Windows: --port COM5)
uv run live/knock_live.py --sim                        # no board: the keys make the knocks
uv run live/knock_live.py --port /dev/ttyACM0 --sim    # the board, and the keys as well
uv run live/knock_live.py --replay ../data/live/<file>.log             # a logged session, original timing
uv run live/knock_live.py --replay ../data/live/<file>.log --speed 2   # twice as fast
```

Only one program can have the serial port: close `capture.py` and other serial
monitors first. The port can be plugged in later or pulled and plugged in
again; the program retries every second and shows the state in the status line.

### Keys

| Key | Does |
|---|---|
| `F` or `F11` | Full screen on and off |
| `T` | Light and dark colours (try both on the projector) |
| `Esc` | Leave full screen; in a window: quit |
| `Q` | Quit |
| `1`–`9` (with `--sim`) | Knock a zone. The keys are laid out like the plate on the numeric keypad; the top row of digits works too |
| `0` or `?` (with `--sim`) | An uncertain knock (`HIT:?`) |

```
 keypad      plate (sensor = zone)     action
 7 8 9       I5  I4  I3                wave hello   nod              clap and cheer
 4 5 6       I6  I8  I2                turn left    jump             turn right
 1 2 3       I7  I0  I1                bow          laugh            hands on head, surprised
```

The zone numbers start at the middle of the bottom row, the row nearest the
breadboard, and run counter-clockwise around the edge (0 bottom-centre,
1 bottom-right, 2 right … 7 bottom-left) with 8 in the centre, as in the
proposal §2; they do not run row by row. An action belongs to a place on the
plate, and so does a keypad key: when the numbers were reassigned on
10 December 2026, the actions and keys stayed where they were.

### What is on the screen

- **Avatar.** Idle (breathing, blinking) → the action of the zone → idle.
  `HIT:?` gives a short "not sure" reaction (head tilted, a shrug, a question
  mark) and no action. "Left" and "right" are the viewer's.
- **A new knock during an action replaces it at once**, also a `?`, and also a
  second knock in the same zone (the action starts again). The display always
  follows the latest knock. The picture blends from the pose it was in, so
  nothing jumps.
- **Plate map.** The cell that was hit lights up and fades to a tint that stays
  until the next knock. For `HIT:?` the outline turns amber and the two sensors
  that were too close to call are framed and marked `?`.
- **Bars.** In each cell, the peak of that sensor from the last `FEAT` line in
  mg, relative to the largest. The largest bar is the darkest, the second
  largest is orange. `SAT` and a red end mean the sensor clipped in that knock
  (`# knock <n> saturated on …`); `OFF` beside a label means the firmware is
  not reading that sensor (`# status sensors=…`).
- **Status lines.** Where the lines come from, the number of knocks (and the
  board's own counter `n`), the time since the last line, the sensors in the
  readout, the settings from the `# knock_live …` line, the bus counters, and
  the host's latency. `BOARD RESTARTED` appears when the firmware reports that
  its watchdog reset it. The firmware repeats its settings line every 5 s, so
  "last line" above about 5 s means the board has gone quiet.
- **Latency.** For every `HIT` line the time from its arrival on the laptop to
  the end of the first frame that shows it. This is the host's share of the
  100 ms budget of §7.4; it does not include the board or the USB link.
  `--trace` prints it for every hit, and a summary is printed on exit.

Lines that are damaged or unknown are counted ("bad lines") and otherwise
ignored.

### Log files

Every line from the port and every simulated line is written with its host time
to `data/live/<date_time>.log` at the top of the repository, beside the bench
recordings in `data/bench`; seen from `host/` that is `../data/live/`. The
place does not depend on the directory the program is started from, and the
program prints the full path when it starts. `data/` is git-ignored.
`--log-dir DIR` writes somewhere else, `--no-log` writes none. A replay writes
no log. The format is one line per received line:

```
## host log of knock_live.py, started 2026-12-09 14:03:22
## columns: seconds since the start, source, line (tab-separated)
0.000000	port	# knock_live 0.1.0 thr_mg=300.0 ratio=1.30 gains=1.0000,…
3.412345	port	HIT:3
3.415012	port	FEAT:1,101.2,80.4,…
```

`--replay` also accepts a file of bare lines (`HIT:3`, `FEAT:…`, one per line,
no time column), for a script written by hand: each `HIT` then follows the
previous one after one second. `--max-gap S` shortens long pauses of a log.

### Other options

`--fullscreen`, `--dark`, `--size 1920x1080`, `--fps 60`, `--baud`,
`--exit-at-end` (close after a replay), `--duration S` (close after S seconds),
`--trace` (print every change of the avatar's state and each latency).

## Rehearsing without the board

1. `uv run live/knock_live.py --sim --fullscreen` on the projector: go through
   the nine keys and `0`, check that each action can be told from the back of
   the room, press `T` to compare the two colour sets.
2. Replay a script. `--sim` writes a log; play it again with
   `--replay ../data/live/<file>.log`, or write a file of bare lines by hand.
3. Without any screen (for example over ssh), the same code runs with SDL's
   dummy driver; keys can be given by a script:

   ```sh
   SDL_VIDEODRIVER=dummy uv run live/knock_live.py --sim \
       --sim-keys "7@0.5,5@1.5,?@2.5" --duration 5 --trace --no-log
   ```

   `--trace` then prints the sequence of states. To look at the drawing itself,
   save pictures of every pose (the idle pose, each action, "not sure", and a
   sheet with all of them):

   ```sh
   SDL_VIDEODRIVER=dummy uv run live/knock_live.py --poses ../data/live/poses
   ```

## The evaluation

```sh
uv run live/evaluate.py --port /dev/ttyACM0                               # 10 knocks per zone, shuffled
uv run live/evaluate.py --port /dev/ttyACM0 --per-zone 5 --order sequential
uv run live/evaluate.py --sim --per-zone 2                                # rehearsal: type the knocks
uv run live/evaluate.py --replay ../data/live/<file>.log --labels <file>  # score a log again
```

Close `knock_live.py` first (one program per port). The terminal asks for one
zone at a time and takes the next `HIT` line, with its `FEAT`, as the answer:

```
[  1/90] knock zone 3 (top-right, keypad 9)
          HIT:3  ok
[  2/90] knock zone 0 (bottom-centre, keypad 2)
          HIT:1  WRONG (asked for 0)
```

Type a command and press Enter at any time:

| Command | Does |
|---|---|
| `r` | Redo: take the last answer back (a slip of the hand, a knock in the wrong cell) and ask for it again. Repeat to go further back; a skip can be taken back too |
| `s` | Skip the zone that is asked for |
| `q` | Stop now and score what there is (Ctrl-C does the same) |
| `1`–`9`, `0` (with `--sim`) | A simulated knock in that keypad position; `0` is a not-sure knock |

A `HIT` that follows an answer within 0.4 s is not taken as the next answer
(ring-down, a double tap); it is reported and counted. `--min-gap S` changes the
time, `--min-gap 0` turns this off. The order is shuffled by default; the seed
is printed and saved, and `--seed N` repeats an order.

At the end it prints

- the **accuracy**: correct answers over all scored knocks, a `?` counting as
  not correct; and, beside it, the accuracy over the knocks for which the board
  named a zone;
- the **share of `?`**;
- the mean distance in cm between the centre of the knocked cell and the centre
  of the reported cell (§7.3);
- the **9 × 9 confusion matrix** (rows: knocked zone, columns: reported zone),
  with the `?` answers in a column of their own;

and saves four files as `data/live/<date_time>_eval.*` at the top of the
repository (`../data/live/` from `host/`; `--out DIR` for another directory):

| File | Content |
|---|---|
| `.log` | Every line received, in the format `--replay` reads |
| `.labels` | The true zone of every `HIT` line of the log, in order; `-` for a hit that does not count (taken back with `r`, or ignored) |
| `.json` | The settings line, every trial (asked zone, reported zone, `n`, amplitudes, saturated sensors) and the score |
| `.png` | The confusion matrix |

**Scoring a log.** `--replay FILE` scores a log without the board, with the
label file beside it (`<file>.labels`) or the one given with `--labels`. A
label file can be written by hand for a session recorded with `knock_live.py`:
one entry per `HIT` line, in order, `0`–`8` for the zone that was knocked and
`-` for a hit to leave out, separated by spaces, commas or line ends; `#`
starts a remark. The number of entries must equal the number of `HIT` lines.
The results go to `<out>/<log name>_score.json` and `.png`.

## The trained zone classifier

An optional variant beside the board's rule. The board names the zone of the
sensor with the largest amplitude (`HIT:<zone>`). The classifier instead looks
at all nine amplitudes of the `FEAT` line and was trained on knocks whose zone
is known. Nothing changes on the board, and without `--classifier` both
programs behave as before. What was measured with it, and its limits:
[`docs/app/benchmark1.md`](../../docs/app/benchmark1.md), "Variant: trained
zone classifier".

**Train** it from one or more evaluation files (`*_eval.json` or
`*_score.json`, written by `evaluate.py`):

```sh
uv run live/train_zones.py ../data/live/<a>_eval.json ../data/live/<b>_eval.json \
    --out ../data/live/zone_model.json
```

It prints how the method does on these files and writes the model, trained on
all their knocks. One row per test; the numbers are correct answers:

```text
                                           board's HIT   largest sensor     classifier   classifier with ?
                                   knocks  (its ?)       gains on / off     (no ?)       correct / ? / wrong
leave-one-out, <a>                     90  84 (4)        86 / 87            90           90 / 0 / 0
others -> <a>                          90  84 (4)        86 / 87            89           89 / 1 / 0
```

- *leave-one-out*: every knock is classified by a model trained on the other
  knocks of the same file (with several files also: of all files).
- *others -> a* (two files or more): file `a` is classified by a model trained
  on the other files. This is the number to trust more: the model has seen
  nothing of that session.
- *board's HIT*: the answers of the board in that session, with its `?` in
  brackets. *largest sensor*: the plain rule without the board's `?`, on the
  amplitudes as sent and with the gains removed.
- *classifier with ?*: the classifier answers `?` when its largest probability
  is below 0.40; `--uncertain-below P` sets another value (0 = never `?`).

Files with different amplitudes (`feature=peak` and `feature=early_rms`)
cannot be mixed: train one model for each. A trial without nine usable
amplitudes is left out and counted. Every zone needs knocks.

**Use** it in the evaluation and in the display:

```sh
uv run live/evaluate.py --port /dev/ttyACM0 --classifier ../data/live/zone_model.json
uv run live/evaluate.py --replay ../data/live/<file>.log --classifier ../data/live/zone_model.json
uv run live/knock_live.py --port /dev/ttyACM0 --classifier ../data/live/zone_model.json
```

- `evaluate.py`: the accuracy, the confusion matrix and the plot are those of
  the classifier's answers; the board's score for the same knocks is printed
  below. During a guided session the classifier's answer is printed when the
  `FEAT` line arrives, a moment after the board's `HIT` line. In the JSON
  file, `score` is the classifier's and `score_board` the board's; every trial
  keeps `predicted` (the board) and gets `predicted_classifier`,
  `classifier_probabilities`, `scored` (the answer that was counted) and
  `by_classifier`; `classifier` names the model file. So a log can be scored
  both ways, and a file written with the option can be used for training.
- `knock_live.py`: the avatar and the plate map show the classifier's zone. It
  needs the `FEAT` line, so the display reacts when that line arrives, a few
  ms after the `HIT` line; if none comes within 0.1 s it shows the board's
  answer. A third status line, `zone rule`, says which rule is active, and the
  line under the action's name says `(classifier)` or `(board's rule)`.

**When the classifier is not used**, the board's own answer is shown and
scored, and the program says why:

- the model was trained on another amplitude than the board sends (a `peak`
  model with `feature=early_rms`, or another number of samples);
- no settings line (`# knock_live …`) has been seen, so the gains are unknown.
  The board sends it at start-up and every 5 s while idle. `--sim` sends none,
  so the classifier stays off with typed knocks;
- a sensor has no usable amplitude in that knock (`nan` or 0): that knock
  only.

**The model file** is JSON, readable and small: the amplitude it was trained
for, the nine means and scales, the 9 × 9 weights and nine biases, the
threshold for `?`, the names of the training files (without their directory),
the number of knocks per zone and the cross-validation numbers that were
printed. `data/live/` is git-ignored, so a model there stays on the laptop.
Prediction needs only numpy (`zone_model.py`); training uses scikit-learn
(`train_zones.py`).

**Limits.** A model belongs to the plate, the sensor positions and the way of
knocking it was trained with: train again after moving a sensor, changing the
supports or the plate. It was tried on knocks at zone centres only, from two
sessions. It does not depend on the gains on the board (they are divided out),
and amplitudes that are all larger by the same factor give the same answer;
a sensor that clips breaks that. The probabilities are
those of a small model trained on 90 to 180 knocks: a threshold on them
removes few wrong answers.

## The files

| File | Role | Touches |
|---|---|---|
| `protocol.py` | One line → one typed event; the plate layout and the keypad layout | nothing (pure) |
| `avatar.py` | The state machine Idle → Action → Idle, the pose of every action as a function of time, the skeleton | nothing (pure; the time is an argument) |
| `model.py` | Counts lines, pairs each `HIT` with its `FEAT`, holds what the screen shows, measures the latency | nothing (pure) |
| `scoring.py` | Accuracy, confusion matrix, order of a session, redo/skip bookkeeping, label files | nothing (pure) |
| `sources.py` | The serial-port thread, replay, simulation, the log file | serial port, files, threads |
| `render.py` | Draws the avatar (from shapes, no image files), the map, the bars and the status lines | pygame-ce |
| `knock_live.py` | The window, the keys, the frame loop, the command line | pygame-ce, everything above |
| `evaluate.py` | The guided session in the terminal, the result files, the plot | terminal, files, matplotlib |
| `zone_model.py` | The trained zone classifier: features, prediction, the model file | files (numpy only) |
| `train_zones.py` | Trains a model from evaluation files and prints its cross-validation | files, scikit-learn |

Tests: `uv run pytest` in `host/` (`tests/test_live_*.py`). They need neither
the board nor a screen: the serial path is tested with a fake stream and the
drawing with SDL's dummy driver.

## Not yet tried on real hardware

Everything above was developed with simulated and replayed lines only. On the
first run with the board and a real screen, check:

- that the port opens at 921 600 baud and "bad lines" stays at 0;
- the full-screen key and the window resize on the demo laptop and projector;
- the latency shown in the status line (without a screen, through the reader
  thread with a fake port, the median was 4–5 ms and the largest value 9 ms at
  1280 × 720 and 1920 × 1080; a real display adds its own frame time);
- that the actions are easy to tell apart from the back of the room.
