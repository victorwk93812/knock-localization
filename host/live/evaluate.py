#!/usr/bin/env python3
"""The accuracy number of Benchmark 1: a guided session, or a logged one.

Usage (from host/):

    uv run live/evaluate.py --port /dev/ttyACM0             # 10 knocks per zone
    uv run live/evaluate.py --port /dev/ttyACM0 --per-zone 5 --order sequential
    uv run live/evaluate.py --sim                           # rehearsal, no board
    uv run live/evaluate.py --replay ../data/live/<f>.log --labels <f>.labels
    uv run live/evaluate.py --port /dev/ttyACM0 --classifier ../data/live/zone_model.json

Guided session: the program says "knock zone k", takes the next `HIT` line
(and its `FEAT`) as the answer and asks for the next zone. Type a command and
press Enter at any time:

    r   redo: take the last answer back and ask for it again
    s   skip the zone that is asked for
    q   stop now and score what there is

With --sim the digits 1-9 (laid out like the plate on the numeric keypad) and
0 (not sure) stand in for the board; type one and press Enter.

At the end it prints the accuracy, the share of `?` and the 9 x 9 confusion
matrix, and saves next to the log of the session, in data/live at the top of
the repository (from host/: ../data/live/<date_time>_eval):
.log (every line received), .labels (the true zone of every HIT, so that the
log can be scored again with --replay), .json (trials and score) and .png
(the confusion matrix).

With --classifier (also with --replay) the score is that of the trained zone
classifier (zone_model.py, train_zones.py) on the same knocks; the board's own
answers and their score are printed and saved beside it. A knock the
classifier cannot answer keeps the board's answer.

The scoring itself is in scoring.py (pure); this file is the terminal, the
files and the plot.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import queue
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence, TextIO

import protocol
import scoring
import sources
import zone_model
from model import Stream

DEFAULT_OUT = sources.DATA_DIR
SIM_KEYS = "0123456789?"


@dataclass(frozen=True)
class Command:
    """A line typed by the operator."""

    text: str


#: Typed input has ended (Ctrl-D, or not a terminal).
END_OF_INPUT = Command("\x04")

Item = sources.Line | sources.Status | Command | None


# --------------------------------------------------------------------------
# Guided session
# --------------------------------------------------------------------------


def describe(zone: int) -> str:
    return f"zone {zone} ({protocol.ZONE_NAMES[zone]}, keypad {protocol.ZONE_KEYPAD[zone]})"


def run_guided(
    guide: scoring.Guide,
    stream: Stream,
    items: Iterable[Item],
    out: TextIO,
    log: sources.LineLog | None = None,
    sim: sources.Simulator | None = None,
    clock: Callable[[], float] = time.perf_counter,
    stop_at_end_of_input: bool = False,
    classifier: zone_model.ZoneModel | None = None,
) -> None:
    """Run the session over `items`: received lines, typed commands and None
    for "nothing happened for a moment". Returns when every request is dealt
    with (after the FEAT line of the last knock, or a quiet moment), on `q`,
    or when `items` ends."""

    def ask() -> None:
        if guide.done:
            print("all zones done", file=out, flush=True)
        else:
            print(f"[{guide.position + 1:>3}/{guide.total}] knock {describe(guide.target)}", file=out, flush=True)

    def take(line: sources.Line) -> bool:
        """Feed one line. True if it completes the session's last knock."""
        if log is not None:
            log.write(line)
        event, knock = stream.feed(line.text, line.t, line.source)
        if isinstance(event, protocol.Hit):
            target = guide.target
            if guide.hit(knock):
                answer = "?" if knock.zone is None else str(knock.zone)
                verdict = "not sure" if knock.zone is None else "ok" if knock.zone == target else f"WRONG (asked for {target})"
                print(f"          HIT:{answer}  {verdict}", file=out, flush=True)
                ask()
            else:
                why = "session complete" if guide.done else f"within {guide.min_gap_s:g} s of the last answer"
                print(f"          (extra HIT ignored: {why})", file=out, flush=True)
        elif isinstance(event, protocol.Restarted):
            print(f"          NOTE: the board {event.text}", file=out, flush=True)
        elif isinstance(event, protocol.Feat) and knock is not None and classifier is not None:
            target = guide.answered(knock)
            if target is not None:
                said = classifier.classify(event.amplitudes, knock.zone, stream.settings)
                if said.by_classifier:
                    verdict = "not sure" if said.zone is None else "ok" if said.zone == target else "WRONG"
                    answer = "?" if said.zone is None else str(said.zone)
                    print(f"          classifier, zone {target} asked: {answer}  {verdict}", file=out, flush=True)
                else:
                    print(f"          classifier not used ({said.note}): the board's answer counts", file=out, flush=True)
        return guide.done and isinstance(event, protocol.Feat) and knock is not None

    print(f"{guide.total} knocks. Commands (then Enter): r = redo the last, s = skip, q = stop and score", file=out)
    if sim is not None:
        print("simulation: type 1-9 for a knock (keypad layout), 0 for a not-sure knock", file=out)
    if classifier is not None:
        print(f"zone rule: {classifier.describe()}; its answer follows the board's HIT line", file=out)
    ask()
    for item in items:
        if item is None:
            if guide.done:
                return  # quiet after the last knock: its FEAT is not coming
        elif isinstance(item, sources.Line):
            if take(item):
                return
        elif isinstance(item, sources.Status):
            print(f"          ({item.text})", file=out, flush=True)
        elif item is END_OF_INPUT:
            if stop_at_end_of_input:
                return
        else:
            text = item.text.strip().lower()
            if text == "q":
                return
            if text == "r":
                zone = guide.redo()
                print("          nothing to redo" if zone is None else f"          taken back: zone {zone}", file=out)
                ask()
            elif text == "s":
                zone = guide.skip()
                if zone is not None:
                    print(f"          skipped zone {zone}", file=out)
                    ask()
            elif sim is not None and len(text) == 1 and text in SIM_KEYS:
                zone = None if text in "0?" else protocol.KEYPAD_ZONE[int(text)]
                now = clock()
                done = [take(sources.Line(now, sources.SIM, line)) for line in sim.lines(zone)]
                if any(done):
                    return
            elif text:
                print(f"          {text!r}: not a command (r, s, q)", file=out, flush=True)


def queue_items(q: "queue.Queue", timeout: float = 0.3) -> Iterator[Item]:
    """The queue as an endless stream; None when it stays quiet."""
    while True:
        try:
            yield q.get(timeout=timeout)
        except queue.Empty:
            yield None


def _stdin_reader(q: "queue.Queue", stdin: TextIO) -> None:
    for line in stdin:
        q.put(Command(line))
    q.put(END_OF_INPUT)


# --------------------------------------------------------------------------
# Result files
# --------------------------------------------------------------------------


def _clean(values: Sequence[float] | None) -> list[float | None] | None:
    """NaN and inf are not JSON."""
    if values is None:
        return None
    return [v if math.isfinite(v) else None for v in values]


def _score_dict(result: scoring.Score) -> dict:
    return {
        "trials": result.trials,
        "answered": result.answered,
        "correct": result.correct,
        "uncertain": result.uncertain,
        "accuracy": None if not result.trials else result.accuracy,
        "accuracy_answered": None if not result.answered else result.accuracy_answered,
        "uncertain_share": None if not result.trials else result.uncertain_share,
        "mean_error_cm": None if not result.answered else result.mean_error_cm,
        "zone_accuracy": [None if not result.zone_trials(z) else result.zone_accuracy(z) for z in range(scoring.ZONES)],
        "confusion_rows_knocked_columns_reported": [list(row) for row in result.confusion],
        "uncertain_by_knocked_zone": list(result.uncertain_by_zone),
    }


def result_dict(trials: Sequence[scoring.Trial], result: scoring.Score, stream: Stream, info: dict) -> dict:
    settings = stream.settings
    return {
        "kind": "knock_live evaluation",
        "format": 1,
        **info,
        "settings": None if settings is None else {
            "version": settings.version, "thr_mg": settings.thr_mg, "ratio": settings.ratio,
            "gains": list(settings.gains), **dict(settings.extra),
            # None: the firmware sent no `feature=` (before 17 December 2026: the peak).
            "feature": settings.feature, "feature_samples": settings.feature_samples,
        },  # fmt: skip
        "lines": stream.lines,
        "bad_lines": stream.bad_lines,
        "hits_in_log": len(stream.knocks),
        "watchdog_restarts": stream.restarts,
        "score": _score_dict(result),
        "trials": [
            {"target": t.target, "predicted": t.predicted, "n": t.n, "amplitudes_mg": _clean(t.amplitudes), "saturated": list(t.saturated)}
            for t in trials
        ],
    }


def add_classifier(
    data: dict,
    classifier: zone_model.ZoneModel,
    answers: Sequence[zone_model.Answer],
    board: scoring.Score,
    off_reason: str | None,
) -> dict:
    """Add the classifier's side to the dictionary of `result_dict`, whose
    `score` is then the score of `answers`. In every trial `predicted` stays
    the board's answer, so the file can be read like one without classifier."""
    used = sum(1 for a in answers if a.by_classifier)
    data["scored_with"] = "classifier" if off_reason is None else "board (classifier off)"
    data["classifier"] = {
        "model": classifier.name,
        "trained_for": classifier.trained_for,
        "uncertain_below": classifier.uncertain_below,
        "training_files": list(classifier.training_files),
        "off_reason": off_reason,
        "knocks_by_classifier": used,
        "knocks_by_board": len(answers) - used,
    }
    data["score_board"] = _score_dict(board)
    for trial, answer in zip(data["trials"], answers):
        prediction = answer.prediction
        trial["scored"] = answer.zone
        trial["by_classifier"] = answer.by_classifier
        trial["predicted_classifier"] = prediction.zone if prediction is not None else None
        trial["classifier_probabilities"] = [round(p, 4) for p in prediction.probabilities] if prediction is not None else None
        trial["classifier_note"] = answer.note
    return data


def save_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return path


# Colours of the bench plots (bench/capture.py).
INK, INK_2, MUTED = "#0b0b0b", "#52514e", "#898781"
SURFACE, GRID = "#fcfcfb", "#e1e0d9"
BLUE_DARK, GRAY_DARK = "#184f95", "#6b6a66"


def plot_confusion(result: scoring.Score, path: Path, title: str = "", show: bool = False) -> Path:
    """The confusion matrix as a PNG: one row per knocked zone, shaded by the
    share of that row; the `?` answers in a column of their own, in gray."""
    import matplotlib

    if not show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap, to_rgb
    from matplotlib.patches import Rectangle

    blue = LinearSegmentedColormap.from_list("share", [SURFACE, "#9cc3ee", "#2a78d6", BLUE_DARK])
    gray = LinearSegmentedColormap.from_list("unsure", [SURFACE, "#c9c8c2", GRAY_DARK])
    n = scoring.ZONES
    fig, ax = plt.subplots(figsize=(8.6, 6.6), layout="constrained", facecolor=SURFACE)
    fig.get_layout_engine().set(w_pad=0.15, h_pad=0.1)
    ax.set_facecolor(SURFACE)
    gap = 0.04  # a strip of the surface between the cells

    def cell(x: float, row: int, count: int, total: int, cmap, correct: bool = False) -> None:
        share = count / total if total else 0.0
        color = cmap(share) if count else to_rgb("#f3f2ee")
        ax.add_patch(Rectangle((x + gap, row + gap), 1 - 2 * gap, 1 - 2 * gap, facecolor=color, edgecolor="none"))
        if count:
            dark = sum(to_rgb(color)) / 3 < 0.62
            ax.text(x + 0.5, row + 0.5, str(count), ha="center", va="center", fontsize=12,
                    color="white" if dark else INK, fontweight="bold" if correct else "normal")  # fmt: skip

    for row in range(n):
        total = result.zone_trials(row)
        for col in range(n):
            cell(col, row, result.confusion[row][col], total, blue, correct=row == col)
        cell(n + 0.35, row, result.uncertain_by_zone[row], total, gray)
        accuracy = result.zone_accuracy(row)
        text = "no knocks" if math.isnan(accuracy) else f"{100 * accuracy:.0f} %"
        ax.text(n + 1.6, row + 0.5, text, ha="left", va="center", fontsize=10, color=INK_2)

    # Column heads inside the axes, so that each sits over its own column.
    for col in range(n):
        ax.text(col + 0.5, -0.22, str(col), ha="center", va="center", fontsize=10, color=INK_2)
    ax.text(n + 0.85, -0.22, "?", ha="center", va="center", fontsize=10, color=INK_2)
    ax.text(n / 2, -0.72, "reported zone", ha="center", va="center", fontsize=10, color=INK_2)
    ax.text(n + 0.85, -0.72, "not sure", ha="center", va="center", fontsize=10, color=INK_2)
    ax.text(n + 1.6, -0.72, "correct", ha="left", va="center", fontsize=10, color=INK_2)
    ax.set_xlim(0, n + 2.6)
    ax.set_ylim(n, -1.0)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([r + 0.5 for r in range(n)], [f"{protocol.ZONE_NAMES[r]}  {r}" for r in range(n)])
    # Head of the row names (they are wider than it, so it has room).
    ax.text(-0.12, -0.72, "knocked zone", ha="right", va="center", fontsize=10, color=INK_2, clip_on=False)
    ax.tick_params(length=0, colors=INK_2, labelsize=10)
    for spine in ax.spines.values():
        spine.set_visible(False)
    if result.trials:
        headline = (
            f"Accuracy {100 * result.accuracy:.1f} %  ({result.correct} of {result.trials}),  "
            f"not sure {100 * result.uncertain_share:.1f} %  ({result.uncertain})"
        )
    else:
        headline = "No scored knocks"
    fig.suptitle(headline, x=0.02, ha="left", fontsize=13, fontweight="bold", color=INK)
    if title:
        fig.supxlabel(title, x=0.02, ha="left", fontsize=8, color=MUTED)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=130, facecolor=SURFACE)
    if show:
        plt.show()
    plt.close(fig)
    return path


def finish(
    trials: Sequence[scoring.Trial],
    stream: Stream,
    stem: Path,
    info: dict,
    out: TextIO,
    plot: bool = True,
    show: bool = False,
    classifier: zone_model.ZoneModel | None = None,
) -> scoring.Score:
    """Print the report and write <stem>.json and <stem>.png. With a
    classifier the score (returned, printed first, plotted) is the one of its
    answers; the board's own score is printed and saved beside it."""
    board = scoring.score(trials)
    result, answers, off_reason, title = board, [], None, info.get("source", "")
    print("", file=out)
    if classifier is not None:
        # The settings line repeats every 5 s, so the last one stands for the session.
        off_reason = classifier.why_off(stream.settings)
        answers = [classifier.classify(t.amplitudes, t.predicted, stream.settings) for t in trials]
        result = scoring.score([dataclasses.replace(t, predicted=a.zone) for t, a in zip(trials, answers)])
        used = sum(1 for a in answers if a.by_classifier)
        if off_reason is not None:
            print(f"CLASSIFIER OFF: {off_reason}.", file=out)
            print("The score below is the one of the board's own answers.", file=out)
        else:
            print(f"zone rule: {classifier.describe()}", file=out)
            print(f"           {used} of {len(answers)} knock(s) answered by the classifier", file=out)
            for note, count in Counter(a.note for a in answers if not a.by_classifier).items():
                print(f"           {count} knock(s) kept the board's answer: {note}", file=out)
            title = f"{title}  |  {classifier.describe()}".strip(" |")
        print("", file=out)
    print(scoring.format_report(result), file=out)
    if classifier is not None and off_reason is None:
        print("", file=out)
        if board.trials:
            print(
                f"the board's own answers (HIT lines) for the same knocks: accuracy {100 * board.accuracy:.1f} % "
                f"({board.correct} of {board.trials}), not sure {board.uncertain}",
                file=out,
            )
    if stream.bad_lines:
        print(f"\nnote: {stream.bad_lines} damaged or unknown line(s) ignored", file=out)
    if stream.restarts:
        print(f"note: the board was restarted by its watchdog {stream.restarts} time(s) during the session", file=out)
    print("", file=out)
    data = result_dict(trials, result, stream, info)
    if classifier is not None:
        add_classifier(data, classifier, answers, board, off_reason)
    print(f"json: {save_json(stem.with_suffix('.json'), data)}", file=out)
    if plot:
        print(f"plot: {plot_confusion(result, stem.with_suffix('.png'), title, show)}", file=out)
    return result


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Benchmark 1 evaluation: accuracy, share of ?, confusion matrix.")
    p.add_argument("--port", help="serial port of the ST-LINK virtual COM port, e.g. /dev/ttyACM0 or COM5")
    p.add_argument("--baud", type=int, default=protocol.DEFAULT_BAUD)
    p.add_argument("--sim", action="store_true", help="typed digits 1-9 (keypad layout) and 0 stand in for knocks")
    p.add_argument("--per-zone", type=int, default=10, metavar="N", help="knocks per zone (default 10)")
    p.add_argument("--order", choices=[scoring.SHUFFLED, scoring.SEQUENTIAL], default=scoring.SHUFFLED)
    p.add_argument("--seed", type=int, help="seed of the shuffled order (default: from the clock; it is printed and saved)")
    p.add_argument("--min-gap", type=float, default=0.4, metavar="S", help="ignore a HIT that follows an answer within S seconds (default 0.4)")
    p.add_argument("--replay", type=Path, metavar="FILE", help="score a logged session instead (needs its labels)")
    p.add_argument("--labels", type=Path, metavar="FILE", help="label file of the log (default: the log's name with .labels)")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="directory for the result files (default: data/live at the top of the repository)")
    p.add_argument("--classifier", type=Path, metavar="MODEL.json", help="score the answers of the trained zone classifier (train_zones.py); the board's own are kept beside them")
    p.add_argument("--no-plot", action="store_true", help="do not write the PNG")
    p.add_argument("--show", action="store_true", help="also open the plot in a window")
    return p


def _replay(args, out: TextIO, classifier: zone_model.ZoneModel | None = None) -> int:
    labels_path = args.labels or args.replay.with_suffix(".labels")
    stream = Stream()
    for entry in sources.load_log(args.replay):
        stream.feed(entry.text, entry.t, entry.source)
    labels = scoring.parse_labels(labels_path.read_text(encoding="utf-8"))
    trials = scoring.label_hits(stream.knocks, labels)
    print(f"{args.replay}: {len(stream.knocks)} HIT line(s), {len(trials)} scored with {labels_path}", file=out)
    info = {"source": f"replay of {args.replay.name}", "log": str(args.replay), "labels": str(labels_path)}
    finish(trials, stream, args.out / f"{args.replay.stem}_score", info, out, not args.no_plot, args.show, classifier)
    return 0


def _guided(args, out: TextIO, stdin: TextIO, classifier: zone_model.ZoneModel | None = None) -> int:
    seed = args.seed if args.seed is not None else int(time.time()) % 100_000
    guide = scoring.Guide(scoring.trial_order(args.per_zone, args.order, seed), args.min_gap)
    q: "queue.Queue" = queue.Queue()
    log = sources.LineLog(sources.log_path(args.out, suffix="_eval"), time.perf_counter())
    stem = log.path.with_suffix("")
    print(f"log: {log.path}", file=out)
    if args.order == scoring.SHUFFLED:
        print(f"order: shuffled, seed {seed}", file=out)
    reader = None
    if args.port:
        reader = sources.PortReader(lambda: sources.open_serial(args.port, args.baud), q, label=args.port)
        reader.start()
    threading.Thread(target=_stdin_reader, args=(q, stdin), name="stdin", daemon=True).start()
    stream = Stream()
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        run_guided(guide, stream, queue_items(q), out, log, sources.Simulator(q) if args.sim else None, stop_at_end_of_input=not args.port, classifier=classifier)
    except KeyboardInterrupt:
        print("\nstopped", file=out)
    finally:
        if reader is not None:
            reader.stop()
        log.close()
    labels_path = stem.with_suffix(".labels")
    labels_path.write_text(scoring.format_labels(guide.labels(), f"labels of {log.path.name}"), encoding="utf-8")
    print(f"labels: {labels_path}", file=out)
    info = {
        "source": " + ".join(n for n in (args.port, "typed keys (simulation)" if args.sim else None) if n),
        "started": started,
        "log": str(log.path),
        "labels": str(labels_path),
        "per_zone": args.per_zone,
        "order": args.order,
        "seed": seed if args.order == scoring.SHUFFLED else None,
        "requests": guide.total,
        "requests_done": guide.position,
        "skipped": guide.skipped,
        "redone": guide.redone,
        "ignored_hits": guide.ignored,
    }
    if guide.skipped or guide.redone or guide.ignored or not guide.done:
        print(
            f"\n{guide.position} of {guide.total} requests done; {guide.skipped} skipped, "
            f"{guide.redone} redone, {guide.ignored} extra HIT(s) ignored",
            file=out,
        )
    finish(guide.trials(), stream, stem, info, out, not args.no_plot, args.show, classifier)
    return 0


def main(argv: Sequence[str] | None = None, out: TextIO | None = None, stdin: TextIO | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = out if out is not None else sys.stdout
    try:
        classifier = zone_model.load(args.classifier) if args.classifier else None
        if args.replay:
            if args.port or args.sim:
                raise ValueError("--replay scores a log; it cannot be combined with --port or --sim")
            return _replay(args, out, classifier)
        if not (args.port or args.sim):
            raise ValueError("give --port PORT, --sim, or --replay FILE with --labels FILE")
        return _guided(args, out, stdin if stdin is not None else sys.stdin, classifier)
    except (ValueError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
