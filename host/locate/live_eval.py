"""`locate live-eval`: the error of a trained model on knocks at known points,
taken live, in cm.

    uv run python -m locate live-eval --port /dev/ttyACM0 --model <model> --person A
    uv run python -m locate live-eval --sim --model <model>                # a rehearsal, no board
    uv run python -m locate live-eval --replay <dir>/raw.log --model <model>   # score a recorded run again

**Guided run.** The program asks for one point after the other (default: the
7 x 5 grid of the recorder, every point `--per-point` times, shuffled), takes
the next knock as the answer and shows its estimate. It is a session of the
recorder with an estimate added: the order, the rule for when a knock counts
(the firmware armed, the target shown for `--settle` seconds), undo, skip and
pause are `collect/kc_session.Collector`, the window is `collect/kc_view`,
and the directory it writes (`raw.log`, `labels.jsonl`, `session.json`,
`knocks.npz`) is a session of dataset format 1, so the same knocks can go
through `locate evaluate` later. Commands as in the recorder; `r` (redo)
does the same as `u`: the last answer is taken back and asked for again.

**Replay.** `--replay raw.log` with the labels of that log (default: the
`labels.jsonl` beside it) computes the estimates again from the logged lines
and gives the same trials and the same score; only the times differ.

**Result.** `live_eval.json` (trials, score, counts, timing), `live_eval.md`
(the summary), `live_eval_map.png` (an arrow from every true point to its
estimate) and `live_eval_hist.png` (the errors), in the session's directory.
From a replay the names start with `live_eval_replay`. The files name the
model, the log and the session by base name only.

The score counts a knock without an estimate: the shares "within 2 cm" and
"within 3.2 cm" are over all scored knocks, the mean, median and 90th
percentile over the knocks that have an estimate, and the share without one
is given beside them. 3.2 cm is the mean error of a perfect zone classifier
for knocks spread evenly over the plate (`metrics.quantization_floor`).
"""

from __future__ import annotations

import json
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Callable, Sequence, TextIO

import numpy as np

import evaluation
import kc_paths
import kc_protocol as kp
import kc_session as cs
import kc_sim
import kc_store as ks
import knock_collect
import knockset
import live_app
import metrics
import plate as geometry
import sources
import trained as tr
from evaluate import queue_items
from live_estimate import Estimate, Estimator

#: Where guided runs are written: data/locate/live-eval at the top of the
#: repository. `data/` is git-ignored.
EVAL_DIR = kc_paths.HOST_DIR.parent / "data" / "locate" / "live-eval"
SET_NAME = "live-eval"
DEFAULT_PER_POINT = 2
RESULT_KIND = "knock-locate-live-eval"
RESULT_VERSION = 1
#: Error limits of the summary, cm: the 2 cm target of the proposal, and the
#: floor of Benchmark 1 (computed, about 3.2).
TARGET_CM = 2.0

TEXT_COMMANDS = "r or u = take the last answer back, s = skip the point this time, S = skip it altogether, p = pause/resume, q = stop and score"


def floor_cm() -> float:
    return metrics.quantization_floor()


# --------------------------------------------------------------------------
# The guided session
# --------------------------------------------------------------------------


class EvalCollector(cs.Collector):
    """A collection session that also estimates the position of every knock
    it takes. `estimates` holds them by the log line of the knock's first
    line, the key the label journal uses."""

    def __init__(self, *args, estimator: Estimator, **kwargs) -> None:
        self.estimator = estimator
        self.estimates: dict[int, Estimate] = {}
        self.last_estimate: Estimate | None = None
        super().__init__(*args, **kwargs)

    def _finish(self, knock: kp.RawKnock, now: float) -> None:
        before = len(self.labels)
        super()._finish(knock, now)
        if len(self.labels) == before:
            return  # ignored: not taken for a point
        label = self.labels[-1]
        estimate = self.estimator.estimate(knock, now)
        estimate.true_cm = (label.x_cm, label.y_cm)
        self.estimates[label.log_line] = estimate
        if label.accepted:
            self.last_estimate = estimate
            self._note("knock" if estimate.ok else "warn", estimate_text(estimate))


def estimate_text(estimate: Estimate) -> str:
    error = estimate.error_cm()
    tail = "" if error is None else f"   error {error:.1f} cm"
    return f"estimate: {estimate.position_text()}{tail}   (lines {estimate.receive_s * 1000:.0f} ms, estimate {estimate.compute_s * 1000:.1f} ms)"


class EvalApp(knock_collect.App):
    """The collection window with the estimate of the last knock on it."""

    def handle_event(self, event) -> None:
        if event.type == self.pg.KEYDOWN and event.key == self.pg.K_r:
            self.driver.command("undo", self.clock())
        else:
            super().handle_event(event)

    def keys_text(self) -> tuple[str, ...]:
        last = self.driver.session.last_estimate
        if last is None:
            head = "no estimate yet"
        elif last.ok:
            head = f"last estimate ({last.xy_cm[0]:+.1f}, {last.xy_cm[1]:+.1f}) cm,  error {last.error_cm():.1f} cm"
        else:
            head = f"last knock: no estimate ({last.reason})"
        return (head, "R or U take the last answer back") + super().keys_text()

    def overlay(self, now: float) -> None:
        import live_view

        last = self.driver.session.last_estimate
        if last is not None:
            live_view.draw_estimate_mark(self.screen, self.layout.plate, self.layout.unit, self.theme, last)
            if last.t_shown is None:
                last.t_shown = now


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------


def trial(label: ks.Label, estimate: Estimate | None) -> dict:
    """One scored knock: where it was, what the model said."""
    truth = np.array([[label.x_cm, label.y_cm]])
    out = {
        "log_line": label.log_line,
        "knock_n": label.knock_n,
        "point": label.point,
        "x_cm": label.x_cm,
        "y_cm": label.y_cm,
        "zone": int(geometry.zone_of(truth)[0]),
        "est_x_cm": None,
        "est_y_cm": None,
        "est_zone": None,
        "error_cm": None,
        "flags": "",
        "reason": "the knock is not whole in the log",
        "notes": [],
    }
    if estimate is not None:
        out.update(flags=estimate.flags, reason=estimate.reason, notes=list(estimate.notes))
        if estimate.ok:
            x, y = estimate.xy_cm
            out.update(est_x_cm=x, est_y_cm=y, est_zone=estimate.zone, error_cm=float(np.hypot(x - label.x_cm, y - label.y_cm)))
    return out


def trials_of(labels: Sequence[ks.Label], estimates: dict[int, Estimate]) -> list[dict]:
    """The trials of the knocks that count (accepted, not taken back), in
    the order of the log."""
    return [trial(label, estimates.get(label.log_line)) for label in sorted(labels, key=lambda k: k.log_line) if label.accepted]


def _arrays(trials: Sequence[dict]) -> tuple[np.ndarray, np.ndarray]:
    truth = np.array([[t["x_cm"], t["y_cm"]] for t in trials], dtype=float).reshape(-1, 2)
    nan = float("nan")
    est = np.array([[nan if t["est_x_cm"] is None else t["est_x_cm"], nan if t["est_y_cm"] is None else t["est_y_cm"]] for t in trials], dtype=float).reshape(-1, 2)
    return truth, est


def score(trials: Sequence[dict]) -> dict:
    """The numbers of the summary (see the module text)."""
    truth, est = _arrays(trials)
    out = metrics.summarize(est, truth)
    error = np.linalg.norm(est - truth, axis=1)
    have = np.isfinite(error)
    n = len(trials)
    floor = floor_cm()
    out.update(
        target_cm=TARGET_CM,
        b1_floor_cm=floor,
        within_target_share=float((error[have] <= TARGET_CM).sum() / n) if n else float("nan"),
        within_b1_floor_share=float((error[have] <= floor).sum() / n) if n else float("nan"),
        max_cm=float(error[have].max()) if have.any() else float("nan"),
    )
    return out


def _spread_ms(values: list[float]) -> dict | None:
    if not values:
        return None
    a = np.asarray(values, dtype=float) * 1000.0
    return {"n": len(a), "median_ms": float(np.median(a)), "p90_ms": float(np.percentile(a, 90)), "max_ms": float(a.max())}


def timing(labels: Sequence[ks.Label], estimates: dict[int, Estimate], source: str) -> dict:
    used = [estimates[k.log_line] for k in labels if k.accepted and k.log_line in estimates]
    shown = [e.total_s for e in used if e.total_s is not None]
    return {
        "source": source,
        "receive": _spread_ms([e.receive_s for e in used]),
        "compute": _spread_ms([e.compute_s for e in used]),
        "first_line_to_screen": _spread_ms(shown),
    }


def result_dict(model: tr.Trained, trials: Sequence[dict], *, info: dict, counts: dict, timing_info: dict, synthetic_knocks: bool | None, what: str) -> dict:
    truth, est = _arrays(trials)
    synthetic = knockset.combine_marks([model.synthetic, synthetic_knocks])
    parts = [text for flag, text in ((model.synthetic, "the model was trained on synthetic sessions"), (synthetic_knocks, f"the knocks are {what}")) if flag]
    cv = model.cv_median_cm()
    result = {
        "kind": RESULT_KIND,
        "version": RESULT_VERSION,
        "synthetic": synthetic,
        "notice": ("SYNTHETIC DATA: " + "; ".join(parts) + ". It proves the code, not the method.") if synthetic else "",
        "model": {
            "file": Path(str(model.info.get("file", ""))).name,
            "method": model.name,
            "imu_only": bool(model.info.get("imu_only")),
            "knocks_fitted": model.info["knocks"]["fitted"],
            "sessions": [s["name"] for s in model.info["sessions"] if s.get("fitted_on")],
            "cross_validated_median_cm": None if cv is None else {"split": cv[0], "median_cm": cv[1]},
            "synthetic": model.synthetic,
        },
        **info,
        "counts": counts,
        "score": score(trials),
        "no_estimate_reasons": dict(Counter(t["reason"] for t in trials if t["error_cm"] is None)),
        "per_point": metrics.per_point(est, truth) if len(trials) else [],
        "trials": list(trials),
        "timing": timing_info,
    }
    return evaluation._jsonable(result)


def _pct(value) -> str:
    return "-" if value is None else f"{100 * value:.1f} %"


def _cm(value) -> str:
    return "-" if value is None else f"{value:.2f} cm"


def markdown(result: dict) -> str:
    s, m = result["score"], result["model"]
    lines = ["# Benchmark 2, live evaluation", ""]
    if result["synthetic"]:
        lines += [f"**{result['notice']}**", ""]
    cv = m["cross_validated_median_cm"]
    lines += [
        f"Model `{m['file']}`: method `{m['method']}`, fitted on {m['knocks_fitted']} knocks of {', '.join(m['sessions']) or '-'}"
        + (f"; cross-validated median error {cv['median_cm']:.2f} cm ({cv['split']})." if cv else "."),
        f"Knocks: {result['source']}, log `{result['log']}`, labels `{result['labels']}`.",
        "",
        "| | |",
        "|---|---|",
        f"| knocks scored | {s['knocks']} |",
        f"| with an estimate | {s['estimated']} ({_pct(1 - s['no_estimate_share'] if s['no_estimate_share'] is not None else None)}) |",
        f"| mean error | {_cm(s['mean_cm'])} |",
        f"| median error | {_cm(s['median_cm'])} |",
        f"| 90th percentile | {_cm(s['p90_cm'])} |",
        f"| largest error | {_cm(s['max_cm'])} |",
        f"| within {s['target_cm']:g} cm | {_pct(s['within_target_share'])} of the scored knocks |",
        f"| within {s['b1_floor_cm']:.1f} cm (floor of Benchmark 1) | {_pct(s['within_b1_floor_share'])} of the scored knocks |",
        f"| zone of the estimate is the zone of the point | {_pct(s['zone_accuracy_all'])} of the scored knocks |",
        "",
        "Mean, median, 90th percentile and largest error are over the knocks with an estimate; the shares count a knock "
        "without one as a miss.",
        "",
    ]
    c = result["counts"]
    lines += ["Session: " + ", ".join(f"{key.replace('_', ' ')} {value}" for key, value in c.items()) + ".", ""]
    if result["no_estimate_reasons"]:
        lines += ["No estimate:", ""] + [f"- {count} x {reason}" for reason, count in result["no_estimate_reasons"].items()] + [""]
    t = result["timing"]
    rows = [(label, t[key]) for key, label in (("first_line_to_screen", "first line of a knock to its estimate on the screen"), ("receive", "first line to last line"), ("compute", "last line to the estimate ready")) if t.get(key)]
    if rows:
        lines += [f"Time per knock ({t['source']}):", ""]
        lines += [f"- {label}: median {v['median_ms']:.1f} ms, 90th percentile {v['p90_ms']:.1f} ms, largest {v['max_ms']:.1f} ms" for label, v in rows]
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------


def _suptitle(fig, text: str, result: dict) -> None:
    if result["synthetic"]:
        text += "\nSYNTHETIC DATA: proves the code, not the method"
    fig.suptitle(text, x=0.01, ha="left", fontsize=10, fontweight="bold")


def plot_map(result: dict, path: Path) -> Path:
    """Every scored knock as an arrow from the point that was asked for to
    the estimate, coloured by its length; a cross where there is none."""
    import capture
    import figures
    from matplotlib.colors import LinearSegmentedColormap, Normalize

    plt = figures._pyplot()
    trials = result["trials"]
    errors = [t["error_cm"] for t in trials if t["error_cm"] is not None]
    top = max(float(np.percentile(errors, 98)) if errors else 1.0, 0.5)
    cmap = LinearSegmentedColormap.from_list("error", figures.ERROR_RAMP[1:])
    norm = Normalize(0.0, top, clip=True)
    fig, ax = plt.subplots(figsize=(7.6, 5.4))
    figures._plate(ax)
    for t in trials:
        if t["error_cm"] is None:
            ax.plot(t["x_cm"], t["y_cm"], "x", color=capture.SERIES[1], markersize=8, markeredgewidth=1.6, zorder=6)
            continue
        ax.annotate(
            "", xy=(t["est_x_cm"], t["est_y_cm"]), xytext=(t["x_cm"], t["y_cm"]), zorder=5,
            arrowprops={"arrowstyle": "-|>", "color": cmap(norm(t["error_cm"])), "linewidth": 1.2, "shrinkA": 0, "shrinkB": 0, "mutation_scale": 8},
        )  # fmt: skip
    truth, _ = _arrays(trials)
    if len(truth):
        ax.plot(truth[:, 0], truth[:, 1], ".", color=capture.INK, markersize=5, zorder=7)
    ax.set_xlabel("x, cm (the breadboard edge is at the bottom)     + accelerometer   o disc   x no estimate")
    ax.set_ylabel("y, cm")
    s = result["score"]
    median = "-" if s["median_cm"] is None else f"{s['median_cm']:.2f} cm"
    ax.set_title(f"{result['model']['method']}: median error {median}, {s['estimated']} of {s['knocks']} knocks with an estimate")
    fig.tight_layout(rect=(0, 0, 0.88, 0.9))
    bar_ax = fig.add_axes((0.9, 0.2, 0.018, 0.55))
    bar = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=bar_ax)
    bar.set_label(f"error, cm (scale ends at {top:.1f})")
    bar.outline.set_visible(False)
    _suptitle(fig, "Live evaluation: an arrow from each point knocked (black) to its estimate", result)
    return capture._finish(plt, fig, path, False)


def plot_hist(result: dict, path: Path) -> Path:
    """Histogram of the errors, with the 2 cm target, the floor of
    Benchmark 1 and the median marked."""
    import capture
    import figures

    plt = figures._pyplot()
    s = result["score"]
    errors = np.array([t["error_cm"] for t in result["trials"] if t["error_cm"] is not None], dtype=float)
    top = max(float(errors.max()) if len(errors) else 0.0, s["b1_floor_cm"] + 0.5, 4.0)
    step = 0.25 if top <= 6 else 0.5 if top <= 14 else 1.0
    bins = np.arange(0.0, top + step, step)
    fig, ax = plt.subplots(figsize=(8.6, 4.2))
    ax.hist(errors, bins=bins, color=figures.SERIES[0], edgecolor=capture.SURFACE, linewidth=0.8, zorder=3)
    marks = [(s["target_cm"], f"target {s['target_cm']:g} cm", capture.INK_2, (4, 2)), (s["b1_floor_cm"], f"floor of Benchmark 1, {s['b1_floor_cm']:.1f} cm", capture.MUTED, (1, 1.5))]
    if s["median_cm"] is not None:
        marks.append((s["median_cm"], f"median {s['median_cm']:.2f} cm", figures.SERIES[1], None))
    for x, label, color, dashes in marks:
        ax.axvline(x, color=color, linewidth=1.6, label=label, zorder=4, **({"dashes": dashes} if dashes else {}))
    ax.set_xlim(0, bins[-1])
    ax.set_xlabel("error of the estimate, cm")
    ax.set_ylabel("knocks")
    ax.yaxis.get_major_locator().set_params(integer=True)
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0))
    within = "-" if s["within_target_share"] is None else f"{100 * s['within_target_share']:.0f} %"
    ax.set_title(f"{result['model']['method']}: {within} of {s['knocks']} knocks within {s['target_cm']:g} cm; {s['no_estimate']} without an estimate")
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    _suptitle(fig, "Live evaluation: distribution of the error", result)
    return capture._finish(plt, fig, path, False)


def write_outputs(result: dict, directory: Path | str, stem: str = "live_eval", plots: bool = True) -> list[Path]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = [directory / f"{stem}.json", directory / f"{stem}.md"]
    written[0].write_text(json.dumps(result, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    written[1].write_text(markdown(result) + "\n", encoding="utf-8")
    if plots and result["trials"]:
        written.append(plot_map(result, directory / f"{stem}_map.png"))
        written.append(plot_hist(result, directory / f"{stem}_hist.png"))
    return written


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def add_options(p) -> None:
    p.add_argument("--model", type=Path, required=True, help="model file of `locate train`")
    live_app.add_source_options(p, "a made-up knock_collect stream; Space, k or --sim-auto knock near the point asked for")
    p.add_argument("--labels", type=Path, metavar="FILE", help="with --replay: the labels of that log (default: labels.jsonl beside it)")
    p.add_argument("--sim-auto", type=float, metavar="S", help="with --sim: knock by itself, S seconds after the point turns green")
    g = p.add_argument_group("session")
    g.add_argument("--points", type=Path, metavar="FILE", help="CSV id,x_cm,y_cm of the points (default: the 7 x 5 grid of the recorder)")
    g.add_argument("--per-point", type=int, default=DEFAULT_PER_POINT, metavar="N", help=f"knocks per point, one per visit, every pass shuffled (default {DEFAULT_PER_POINT})")
    g.add_argument("--seed", type=int, help="seed of the shuffle (default: from the clock; it is saved)")
    g.add_argument("--settle", type=float, default=cs.DEFAULT_SETTLE_S, metavar="S", help="ignore knocks for S seconds after the point changes or a key is pressed (default 1)")
    g.add_argument("--person", type=knock_collect._tag("--person"), default="unknown", help="a tag for the person who knocks, such as A or B. NEVER a real name (default: unknown)")
    g.add_argument("--tool", type=knock_collect._tag("--tool"), default="fingertip")
    g.add_argument("--force", choices=knock_collect.FORCES, default="medium")
    g.add_argument("--note", default="", help="free text for session.json (no names)")
    g.add_argument("--out", type=Path, help="guided: where the session directory is made (default: data/locate/live-eval at the top of the repository); replay: where the result goes (default: beside the log)")
    g = p.add_argument_group("display")
    g.add_argument("--no-window", action="store_true", help="text only: prompts on the terminal, commands typed with Enter")
    g.add_argument("--size", type=knock_collect._parse_size, default=knock_collect.DEFAULT_SIZE, metavar="WxH")
    g.add_argument("--fullscreen", action="store_true")
    g.add_argument("--dark", action="store_true")
    g.add_argument("--no-sound", action="store_true", help="no tone when the next knock begins to count")
    g.add_argument("--no-plots", action="store_true")
    g.add_argument("--duration", type=float, metavar="S", help="stop after S seconds and score what there is (for scripted runs)")
    g.add_argument("--screenshot", type=Path, metavar="PNG", help="save the last frame of the window on exit")


def _report(result: dict, written: Sequence[Path], out: TextIO) -> None:
    print("", file=out)
    print(markdown(result), file=out)
    print("wrote " + ", ".join(p.name for p in written) + f" to {written[0].parent}", file=out)


def log_mark(entries: Sequence[sources.LogEntry], journal: Sequence[dict], session_file: Path) -> bool | None:
    """`knockset.synthetic_mark` for a log and its labels: True if anything
    says that the knocks were made up, False if the labels (of `to-log`), the
    session.json beside the log or the port of every line says that they were
    recorded, None otherwise."""
    marks = [e["synthetic"] for e in journal if "synthetic" in e]
    if session_file.is_file():
        info = json.loads(session_file.read_text(encoding="utf-8"))
        marks.append(knockset.synthetic_mark(info) if isinstance(info, dict) else None)
    origins = {e.source for e in entries}
    if sources.SIM in origins:
        marks.append(True)
    return knockset.combine_marks(marks) if marks else (False if origins == {sources.PORT} else None)


def replay(args, out: TextIO) -> int:
    """Score a logged run again: the estimates are computed from the lines
    of the log, the true points come from its labels."""
    labels_path = args.labels or args.replay.with_name(ks.JOURNAL)
    if not labels_path.is_file():
        raise ValueError(f"{labels_path}: no labels for {args.replay.name} (give --labels FILE)")
    model = live_app.load_model(args.model, out)
    entries = sources.load_log(args.replay)
    journal = ks.read_journal(labels_path)
    state = ks.replay_journal(journal)
    knocks, _, assembler = ks.read_knocks(entries)
    estimator = Estimator(model)
    estimates = {k.log_line: estimator.estimate(knocks[k.log_line], offline=True) for k in state.labels if k.accepted and k.log_line in knocks}
    for label in state.labels:
        if label.log_line in estimates:
            estimates[label.log_line].true_cm = (label.x_cm, label.y_cm)
    trials = trials_of(state.labels, estimates)
    print(f"{args.replay.name}: {len(knocks)} knocks in the log, {len(trials)} scored with {labels_path.name}", file=out)
    counts = ks.counts(state.labels)
    counts.update(ignored=state.ignored, skipped_visits=len(state.skipped), bad_lines=assembler.bad_lines)
    made_up = any(e.get("synthetic") is True for e in journal)
    result = result_dict(
        model, trials, counts=counts, synthetic_knocks=log_mark(entries, journal, args.replay.with_name(ks.SESSION)),
        what="generated (locate to-log of a synthetic session)" if made_up else "from the simulator of host/collect, or replayed",
        info={"source": f"replay of {args.replay.name}", "log": args.replay.name, "labels": labels_path.name, "session": args.replay.resolve().parent.name},
        timing_info=timing(state.labels, estimates, "replay: the lines' times are those of the log, the computing time is this run's"),
    )  # fmt: skip
    written = write_outputs(result, args.out or args.replay.parent, "live_eval_replay", not args.no_plots)
    _report(result, written, out)
    return 0


def guided(args, out: TextIO, stdin: TextIO) -> int:
    if args.sim_auto is not None and not args.sim:
        raise ValueError("--sim-auto needs --sim")
    if args.per_point < 1:
        raise ValueError("--per-point must be at least 1")
    model = live_app.load_model(args.model, out)
    points = cs.read_points(args.points) if args.points else cs.default_points()
    seed = args.seed if args.seed is not None else int(time.time()) % 100_000
    # One knock per visit: as many passes as knocks per point.
    plan = cs.make_plan(len(points), args.per_point, cs.PASSES, args.per_point, seed)
    clock: Callable[[], float] = time.perf_counter
    now = clock()
    offset = time.time() - now
    source = live_app.source_name(args)
    note = (args.note + "  " if args.note else "") + f"live evaluation of model {args.model.name} ({model.name})"
    meta = cs.session_meta(
        points, plan, set_name=SET_NAME, person=args.person, tool=args.tool, force=args.force, note=note,
        order=cs.PASSES, passes=args.per_point, per_point=args.per_point, seed=seed, source=source, started=now + offset,
    )  # fmt: skip
    directory = ks.new_session_dir(args.out or EVAL_DIR, SET_NAME, now + offset)
    session = EvalCollector(directory, meta, points, plan, now=now, epoch=lambda t: t + offset, settle_s=args.settle, estimator=Estimator(model, clock))
    sim = None
    if args.sim:
        sim = kc_sim.CollectSim(live_app.sim_settings(model), args.sim_seed, damage=args.sim_damage, strength=kc_sim.FORCE_STRENGTH.get(args.force, 1.0))
    driver = knock_collect.Driver(session, clock, sim, args.sim_auto, seed=args.sim_seed, source=source)
    reader = None
    if args.port:
        reader = sources.PortReader(lambda: sources.open_serial(args.port, args.baud), driver.queue, label=Path(args.port).name)
        reader.start()

    def until() -> bool:
        return session.done or (args.duration is not None and clock() - now >= args.duration)

    app = None
    try:
        if args.no_window:
            print(f"{len(plan)} knocks at {len(points)} points. Commands (then Enter): {TEXT_COMMANDS}", file=out)
            threading.Thread(target=knock_collect._stdin_reader, args=(driver.queue, stdin), name="stdin", daemon=True).start()
            knock_collect.run_text(driver, queue_items(driver.queue, timeout=0.05), out, until=until)
        else:
            print(f"session: {session.directory}", file=out, flush=True)
            app = EvalApp(driver, args.size, args.fullscreen, args.dark, sound=not args.no_sound)
            app.run(until)
    except KeyboardInterrupt:
        print("\nstopped", file=out)
    finally:
        if reader is not None:
            reader.stop()
        session.close(clock())
        if app is not None:
            if args.screenshot:
                print(f"screenshot: {app.screenshot(args.screenshot)}", file=out)
            app.close()
    counts = session.counts()
    counts.pop("accepted_per_point", None)
    trials = trials_of(session.labels, session.estimates)
    result = result_dict(
        model, trials, counts=counts, synthetic_knocks=bool(args.sim), what="from the simulator of host/collect",
        info={"source": source, "log": ks.RAW_LOG, "labels": ks.JOURNAL, "session": directory.name, "per_point": args.per_point, "seed": seed, "complete": session.done},
        timing_info=timing(session.labels, session.estimates, "live"),
    )  # fmt: skip
    written = write_outputs(result, directory, "live_eval", not args.no_plots)
    _report(result, written, out)
    if not session.done:
        print(f"stopped before all points were done: {counts['accepted']} of {counts['wanted']} knocks", file=out)
    return 0


def run(args, out: TextIO, stdin: TextIO) -> int:
    if args.replay:
        if args.port or args.sim:
            raise ValueError("--replay scores a log; it cannot be combined with --port or --sim")
        return replay(args, out)
    live_app.check_source(args)
    return guided(args, out, stdin)
