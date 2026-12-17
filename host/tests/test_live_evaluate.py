"""Tests for live/scoring.py and live/evaluate.py: the scoring, the guided
session (driven by a prepared list of lines and typed commands; no port, no
terminal) and the scoring of a logged session with a label file."""

from __future__ import annotations

import io
import json
import math
import random
from pathlib import Path

import pytest

import evaluate
import protocol
import scoring
import sources
from evaluate import Command
from model import Knock, Stream
from scoring import Guide, Trial
from sources import Line
from test_live_protocol import FW_FEAT, FW_RESTARTED, FW_SATURATED_ONE, FW_SETTINGS, FW_SETTINGS_EARLY, FW_SETTINGS_PEAK
from test_zone_model import GAINS, WEAK_SENSOR, knock_amplitudes, largest, trained


def _feat(n: int, zone: int | None = None) -> str:
    amplitudes = [50.0] * 9
    if zone is not None:
        amplitudes[zone] = 800.0
    return protocol.format_feat(n, amplitudes)


# ---------------------------------------------------------------- scoring


def test_score_counts_accuracy_uncertain_and_confusion():
    trials = (
        [Trial(0, 0)] * 8 + [Trial(0, 1)] + [Trial(0, None)]  # zone 0: 8 right, 1 wrong, 1 not sure
        + [Trial(2, 2)] * 5 + [Trial(2, 3)] * 3 + [Trial(2, 8)] * 2
        + [Trial(8, None)] * 2
    )  # fmt: skip
    result = scoring.score(trials)
    assert (result.trials, result.answered, result.correct, result.uncertain) == (22, 19, 13, 3)
    assert result.accuracy == pytest.approx(13 / 22)
    assert result.accuracy_answered == pytest.approx(13 / 19)
    assert result.uncertain_share == pytest.approx(3 / 22)
    assert len(result.confusion) == 9 and all(len(row) == 9 for row in result.confusion)
    assert result.confusion[0][:2] == (8, 1) and result.confusion[2][2] == 5
    assert result.confusion[2][3] == 3 and result.confusion[2][8] == 2
    assert sum(map(sum, result.confusion)) == 19
    assert result.uncertain_by_zone == (1, 0, 0, 0, 0, 0, 0, 0, 2)
    assert result.zone_accuracy(0) == pytest.approx(0.8) and result.zone_accuracy(2) == pytest.approx(0.5)
    assert result.zone_accuracy(8) == 0.0 and math.isnan(result.zone_accuracy(5))
    # Errors in cm between cell centres: 0-1 is 10, 2-3 is 6.67, 2-8 is 10.
    assert result.mean_error_cm == pytest.approx((10 + 3 * 20 / 3 + 2 * 10) / 19)


def test_score_of_nothing_and_of_bad_input():
    empty = scoring.score([])
    assert empty.trials == 0 and math.isnan(empty.accuracy) and math.isnan(empty.uncertain_share)
    assert "n/a" in scoring.format_report(empty)
    only_unsure = scoring.score([Trial(2, None)])
    assert only_unsure.accuracy == 0.0 and math.isnan(only_unsure.accuracy_answered) and math.isnan(only_unsure.mean_error_cm)
    for bad in (Trial(9, 0), Trial(0, 9), Trial(-1, 0)):
        with pytest.raises(ValueError):
            scoring.score([bad])


def test_report_text():
    text = scoring.format_report(scoring.score([Trial(0, 0)] * 9 + [Trial(0, 7)] + [Trial(4, None)] * 2 + [Trial(4, 4)] * 8))
    assert "accuracy           85.0 %   (17 of 20 correct" in text
    assert "not sure (?)       10.0 %   (2 of 20)" in text
    assert "accuracy answered  94.4 %   (17 of 18" in text
    rows = {line.split("  ")[0]: line for line in text.splitlines() if line[:1].isdigit()}
    assert len(rows) == 9
    assert rows["0 bottom-centre"].split() == ["0", "bottom-centre", "9", ".", ".", ".", ".", ".", ".", "1", ".", ".", "90.0", "%"]
    assert rows["4 top-centre"].split()[-4:] == [".", "2", "80.0", "%"]
    assert rows["8 centre"].split()[-1] == "n/a"


def test_trial_order():
    sequential = scoring.trial_order(3, scoring.SEQUENTIAL)
    assert sequential == [z for z in range(9) for _ in range(3)]
    shuffled = scoring.trial_order(10, scoring.SHUFFLED, seed=4)
    assert sorted(shuffled) == sorted(scoring.trial_order(10, scoring.SEQUENTIAL)) and shuffled != sorted(shuffled)
    assert shuffled == scoring.trial_order(10, scoring.SHUFFLED, seed=4)
    assert shuffled != scoring.trial_order(10, scoring.SHUFFLED, seed=5)
    assert all(not (a == b == c) for a, b, c in zip(shuffled, shuffled[1:], shuffled[2:]))
    assert sorted(scoring.trial_order(1)) == list(range(9))
    with pytest.raises(ValueError):
        scoring.trial_order(0)
    with pytest.raises(ValueError):
        scoring.trial_order(2, "random")


# ---------------------------------------------------------------- label file


def test_labels_parse_and_format():
    text = "# session 1\n0 0 1, 1\n-  # bounce\n8\n\n3,4\n"
    assert scoring.parse_labels(text) == [0, 0, 1, 1, None, 8, 3, 4]
    assert scoring.parse_labels("") == []
    written = scoring.format_labels([3, None, 8], "labels of x.log")
    assert written.splitlines()[0] == "# labels of x.log" and scoring.parse_labels(written) == [3, None, 8]
    for bad in ("9", "0 x", "10", "?"):
        with pytest.raises(ValueError, match="line 1"):
            scoring.parse_labels(bad)


def test_label_hits_pairs_in_order_and_insists_on_the_count():
    knocks = [Knock(1.0, 3), Knock(2.0, None), Knock(3.0, 5), Knock(4.0, 5)]
    knocks[0].feat = protocol.parse_line(_feat(7, 3))
    knocks[0].saturated = (3,)
    trials = scoring.label_hits(knocks, [3, 4, None, 6])
    assert trials == [Trial(3, 3, 7, knocks[0].feat.amplitudes, (3,)), Trial(4, None), Trial(6, 5)]
    with pytest.raises(ValueError, match="4 HIT line.* 3 entries"):
        scoring.label_hits(knocks, [3, 4, 5])


# ---------------------------------------------------------------- guide


def test_guide_takes_each_hit_as_the_answer():
    guide = Guide([2, 5, 7], min_gap_s=0.4)
    assert (guide.target, guide.position, guide.total, guide.done) == (2, 0, 3, False)
    assert guide.hit(Knock(1.0, 2))
    assert guide.target == 5
    assert guide.hit(Knock(2.0, None))  # the board was not sure: still the answer
    assert guide.hit(Knock(3.0, 6))
    assert guide.done and guide.target is None
    assert not guide.hit(Knock(9.0, 1))  # after the end
    assert guide.trials() == [Trial(2, 2), Trial(5, None), Trial(7, 6)]
    assert guide.labels() == [2, 5, 7, None]
    assert (guide.ignored, guide.redone, guide.skipped) == (1, 0, 0)


def test_guide_ignores_a_second_hit_right_after_an_answer():
    guide = Guide([1, 1, 4], min_gap_s=0.4)
    assert guide.hit(Knock(1.00, 1))
    assert not guide.hit(Knock(1.25, 8))  # ring-down or a second tap
    assert guide.target == 1 and guide.ignored == 1
    assert not guide.hit(Knock(1.39, 8))  # the gap counts from the answer, not from the ignored hit
    assert guide.hit(Knock(1.41, 1))
    assert guide.labels() == [1, None, None, 1]
    assert Guide([1, 1], min_gap_s=0.0).hit(Knock(1.0, 1))


def test_guide_redo_and_skip():
    guide = Guide([0, 1, 2, 3])
    assert guide.redo() is None  # nothing yet
    first, wrong, again = Knock(1.0, 0), Knock(2.0, 5), Knock(3.0, 1)
    guide.hit(first)
    guide.hit(wrong)  # knocked the wrong place by mistake
    assert guide.redo() == 1 and guide.target == 1 and guide.redone == 1
    guide.hit(again)
    assert guide.skip() == 2 and guide.target == 3 and guide.skipped == 1
    assert guide.redo() == 2 and guide.skipped == 0 and guide.redone == 1  # a skip can be taken back too
    assert guide.skip() == 2
    guide.hit(Knock(5.0, 3))
    assert guide.done and guide.skip() is None
    assert guide.trials() == [Trial(0, 0), Trial(1, 1), Trial(3, 3)]
    # One label per HIT: the answer taken back does not count.
    assert guide.labels() == [0, None, 1, 3]
    # A redo right after an answer may be followed by a quick knock.
    quick = Guide([4, 4], min_gap_s=0.4)
    quick.hit(Knock(1.0, 4))
    quick.redo()
    assert quick.hit(Knock(1.1, 4))


def test_guide_trials_carry_the_feat_that_arrives_later():
    guide, stream = Guide([3]), Stream()
    _, knock = stream.feed("HIT:3", 1.0)
    guide.hit(knock)
    stream.feed(FW_FEAT, 1.003)
    stream.feed(FW_SATURATED_ONE, 1.004)
    (trial,) = guide.trials()
    assert trial.n == 12 and trial.amplitudes[3] == 1630.5 and trial.saturated == (3,)


# ---------------------------------------------------------------- guided session


def _lines(*pairs: tuple[float, str]) -> list[Line]:
    return [Line(t, "port", text) for t, text in pairs]


def test_guided_session_with_redo_skip_and_noise(tmp_path):
    guide, stream, out = Guide([0, 3, 8, 5], min_gap_s=0.4), Stream(), io.StringIO()
    log = sources.LineLog(tmp_path / "s_eval.log", t0=0.0)
    items = [
        *_lines((0.1, FW_SETTINGS.strip())),
        None,
        *_lines((1.0, "HIT:0"), (1.003, _feat(1, 0))),
        *_lines((1.2, "HIT:1"), (1.203, _feat(2, 1))),  # bounce: within the gap
        *_lines((2.0, "HIT:4"), (2.003, _feat(3, 4))),  # the operator hit the wrong cell
        Command("r\n"),
        *_lines((3.0, "HIT:3"), (3.003, _feat(4, 3))),
        *_lines((3.5, "garbage"), (3.6, FW_RESTARTED.strip())),
        Command("s\n"),  # zone 8 is skipped
        Command("x\n"),
        sources.Status("port", "/dev/ttyACM0: lost (gone); retrying", ok=False),
        *_lines((5.0, "HIT:?")),
        *_lines((5.003, _feat(1))),  # FEAT of the last knock: the session ends here
        *_lines((9.0, "HIT:2")),  # never read
    ]
    evaluate.run_guided(guide, stream, items, out, log)
    log.close()
    text = out.getvalue()
    assert guide.done and guide.trials() == [
        Trial(0, 0, 1, stream.knocks[0].feat.amplitudes),
        Trial(3, 3, 4, stream.knocks[3].feat.amplitudes),
        Trial(5, None, 1, stream.knocks[4].feat.amplitudes),
    ]
    assert guide.labels() == [0, None, None, 3, 5]
    assert (guide.ignored, guide.redone, guide.skipped) == (1, 1, 1)
    assert len(stream.knocks) == 5 and stream.bad_lines == 1 and stream.restarts == 1

    order = [text.index(s) for s in (
        "[  1/4] knock zone 0 (bottom-centre, keypad 2)", "HIT:0  ok", "[  2/4] knock zone 3 (top-right, keypad 9)",
        "extra HIT ignored: within 0.4 s", "HIT:4  WRONG (asked for 3)", "[  3/4] knock zone 8 (centre, keypad 5)",
        "taken back: zone 3", "HIT:3  ok", "NOTE: the board restarted by the watchdog", "skipped zone 8",
        "[  4/4] knock zone 5", "'x': not a command", "(/dev/ttyACM0: lost (gone); retrying)", "HIT:?  not sure", "all zones done",
    )]  # fmt: skip
    assert order == sorted(order)
    # The log holds every line read, and replays to the same score with the labels.
    entries = sources.load_log(log.path)
    assert len(entries) == 13 and entries[-1].text == _feat(1)
    replayed = Stream()
    for entry in entries:
        replayed.feed(entry.text, entry.t)
    again = scoring.label_hits(replayed.knocks, scoring.parse_labels(scoring.format_labels(guide.labels())))
    assert again == guide.trials()


def test_guided_session_ends_on_q_on_silence_and_at_the_end_of_the_items():
    out = io.StringIO()
    guide = Guide([1, 2, 3])
    evaluate.run_guided(guide, Stream(), [*_lines((1.0, "HIT:1")), Command("q"), *_lines((2.0, "HIT:2"))], out)
    assert guide.position == 1 and not guide.done

    guide = Guide([1])  # the FEAT of the last knock never comes: a quiet moment ends it
    evaluate.run_guided(guide, Stream(), [None, *_lines((1.0, "HIT:1")), None, *_lines((2.0, "HIT:2"))], out)
    assert guide.done and guide.labels() == [1]

    guide = Guide([1, 2])
    evaluate.run_guided(guide, Stream(), _lines((1.0, "HIT:1")), out)
    assert guide.position == 1

    guide = Guide([1, 2])  # typed input ended: only a session without a port stops
    items = [evaluate.END_OF_INPUT, *_lines((1.0, "HIT:1"))]
    evaluate.run_guided(guide, Stream(), items, out)
    assert guide.position == 1
    guide = Guide([1, 2])
    evaluate.run_guided(guide, Stream(), items, out, stop_at_end_of_input=True)
    assert guide.position == 0


def test_guided_session_with_typed_knocks():
    ticks = iter(float(i) for i in range(1, 100))
    guide, stream, out = Guide([0, 4, 8]), Stream(), io.StringIO()
    sim = sources.Simulator(None, seed=2)
    items = [Command("2\n"), Command("1\n"), Command("r\n"), Command("8\n"), Command("0\n"), Command("9\n")]
    evaluate.run_guided(guide, stream, items, out, sim=sim, clock=lambda: next(ticks))
    # 2 = bottom (I0), 1 = bottom-left (wrong, taken back), 8 = top (I4), 0 = not sure.
    assert [(t.target, t.predicted) for t in guide.trials()] == [(0, 0), (4, 4), (8, None)]
    assert all(t.amplitudes is not None for t in guide.trials())
    assert len(stream.knocks) == 4  # the session ended before the last typed key
    assert "simulation: type 1-9" in out.getvalue()


# ---------------------------------------------------------------- command line and files


def test_cli_simulated_session_writes_all_files(tmp_path):
    # A perfect operator and board for 2 knocks per zone, in sequence, plus one "not sure".
    typed = "".join(f"{protocol.ZONE_KEYPAD[z]}\n" for z in range(9) for _ in range(2))
    typed = typed.replace("2\n2\n", "2\n0\n", 1)  # the second knock in zone 0 is not sure
    out = io.StringIO()
    args = ["--sim", "--per-zone", "2", "--order", "sequential", "--min-gap", "0", "--out", str(tmp_path)]
    assert evaluate.main(args, out=out, stdin=io.StringIO(typed)) == 0
    text = out.getvalue()
    assert "accuracy           94.4 %   (17 of 18 correct" in text and "not sure (?)        5.6 %   (1 of 18)" in text
    assert "accuracy answered 100.0 %" in text and "mean error         0.00 cm" in text

    (log,) = tmp_path.glob("*_eval.log")
    stem = log.with_suffix("")
    for suffix in (".labels", ".json", ".png"):
        assert stem.with_suffix(suffix).exists(), suffix
    assert stem.with_suffix(".png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    data = json.loads(stem.with_suffix(".json").read_text())
    assert data["kind"] == "knock_live evaluation" and data["source"] == "typed keys (simulation)"
    assert (data["per_zone"], data["order"], data["seed"], data["requests"], data["requests_done"]) == (2, "sequential", None, 18, 18)
    score = data["score"]
    assert (score["trials"], score["correct"], score["uncertain"]) == (18, 17, 1)
    assert score["accuracy"] == pytest.approx(17 / 18) and score["uncertain_share"] == pytest.approx(1 / 18)
    matrix = score["confusion_rows_knocked_columns_reported"]
    assert [matrix[z][z] for z in range(9)] == [1, 2, 2, 2, 2, 2, 2, 2, 2] and score["uncertain_by_knocked_zone"][0] == 1
    assert len(data["trials"]) == 18 and data["trials"][0] == {
        "target": 0, "predicted": 0, "n": 1, "amplitudes_mg": data["trials"][0]["amplitudes_mg"], "saturated": [],
    }  # fmt: skip
    assert len(data["trials"][0]["amplitudes_mg"]) == 9

    # The saved log and labels give the same score again.
    out2 = io.StringIO()
    assert evaluate.main(["--replay", str(log), "--out", str(tmp_path / "again"), "--no-plot"], out=out2) == 0
    assert "36 line(s)" not in out2.getvalue() and "18 HIT line(s), 18 scored" in out2.getvalue()
    again = json.loads((tmp_path / "again" / f"{log.stem}_score.json").read_text())
    assert again["score"] == score and again["labels"].endswith("_eval.labels")
    assert not (tmp_path / "again" / f"{log.stem}_score.png").exists()


def test_cli_replay_with_a_hand_written_label_file(tmp_path, capsys):
    rng = random.Random(1)
    truth, lines = [], ["## recorded with knock_live.py", f"0.000000\tport\t{FW_SETTINGS.strip()}"]
    t = 1.0
    for n in range(1, 31):
        zone = rng.randrange(9)
        said = zone if n % 5 else (None if n % 10 else (zone + 1) % 9)  # every 5th: wrong or not sure
        truth.append(zone)
        lines += [f"{t:.6f}\tport\t{protocol.format_hit(said)}", f"{t + 0.003:.6f}\tport\t{_feat(n, said)}"]
        t += 1.5
    lines.insert(10, "5.500000\tport\tFEAT:3,1,2")  # a damaged line
    log = tmp_path / "2026-12-09_150000.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    labels = tmp_path / "truth.txt"
    labels.write_text("# who knocked: A\n" + " ".join(map(str, truth[:15])) + "\n" + ",".join(map(str, truth[15:])) + "\n")

    out = io.StringIO()
    assert evaluate.main(["--replay", str(log), "--labels", str(labels), "--out", str(tmp_path / "out")], out=out) == 0
    text = out.getvalue()
    assert "30 HIT line(s), 30 scored" in text
    assert "accuracy           80.0 %   (24 of 30 correct" in text and "not sure (?)       10.0 %   (3 of 30)" in text
    assert "1 damaged or unknown line(s) ignored" in text
    data = json.loads((tmp_path / "out" / "2026-12-09_150000_score.json").read_text())
    assert data["settings"]["version"] == "0.1.0" and data["settings"]["thr_mg"] == 300.0 and data["bad_lines"] == 1
    # This log has the settings line of the firmware before `feature=` existed.
    assert data["settings"]["feature"] is None and data["settings"]["feature_samples"] is None
    assert data["trials"][4]["amplitudes_mg"][0] is not None
    assert (tmp_path / "out" / "2026-12-09_150000_score.png").stat().st_size > 5000

    # Errors: a label count that does not fit, a missing label file, bad options.
    labels.write_text("0 1 2\n")
    assert evaluate.main(["--replay", str(log), "--labels", str(labels), "--out", str(tmp_path / "out")], out=out) == 2
    assert "30 HIT line(s) but the label file has 3 entries" in capsys.readouterr().err
    assert evaluate.main(["--replay", str(log), "--out", str(tmp_path / "out")], out=out) == 2  # no <log>.labels
    assert evaluate.main([], out=out) == 2
    assert evaluate.main(["--replay", str(log), "--sim"], out=out) == 2


def test_default_result_directory_is_in_the_repository_not_the_current_directory(tmp_path, monkeypatch):
    root = Path(evaluate.__file__).resolve().parents[2]
    monkeypatch.chdir(tmp_path)
    for argv in (["--sim"], ["--replay", "x.log"]):
        out_dir = evaluate.build_parser().parse_args(argv).out
        assert out_dir == root / "data" / "live" and out_dir.is_absolute()
    assert evaluate.build_parser().parse_args(["--sim", "--out", "elsewhere"]).out == Path("elsewhere")
    assert not list(tmp_path.iterdir())


def test_json_has_no_nan(tmp_path):
    stream = Stream()
    _, knock = stream.feed("HIT:?", 1.0)
    stream.feed("FEAT:1," + ",".join(["nan"] * 17), 1.002)
    trials = scoring.label_hits(stream.knocks, [2])
    out = io.StringIO()
    result = evaluate.finish(trials, stream, tmp_path / "x", {"source": "test"}, out)
    data = json.loads((tmp_path / "x.json").read_text())  # strict JSON: would fail on NaN
    assert data["trials"][0]["amplitudes_mg"] == [None] * 9 and data["score"]["accuracy_answered"] is None
    assert data["score"]["accuracy"] == 0.0 and result.uncertain == 1
    assert (tmp_path / "x.png").exists()
    empty = evaluate.finish([], Stream(), tmp_path / "empty", {}, out)
    assert empty.trials == 0 and json.loads((tmp_path / "empty.json").read_text())["score"]["accuracy"] is None


@pytest.mark.parametrize(
    "settings_line, feature, samples, ratio",
    [(FW_SETTINGS_EARLY, "early_rms", 4, 1.10), (FW_SETTINGS_PEAK, "peak", None, 1.05), (FW_SETTINGS, None, None, 1.30)],
)
def test_replay_stores_the_feature_of_the_settings_line(tmp_path, settings_line, feature, samples, ratio):
    lines = ["## recorded with knock_live.py", f"0.000000\tport\t{settings_line.strip()}"]
    for n, zone in enumerate([3, 4, 5], start=1):
        lines += [f"{n:.6f}\tport\t{protocol.format_hit(zone)}", f"{n + 0.003:.6f}\tport\t{_feat(n, zone)}"]
    log = tmp_path / "2026-12-17_100000.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (tmp_path / "truth.txt").write_text("3 4 5\n")
    out = io.StringIO()
    args = ["--replay", str(log), "--labels", str(tmp_path / "truth.txt"), "--out", str(tmp_path / "out"), "--no-plot"]
    assert evaluate.main(args, out=out) == 0
    assert "3 HIT line(s), 3 scored" in out.getvalue() and "damaged" not in out.getvalue()
    data = json.loads((tmp_path / "out" / "2026-12-17_100000_score.json").read_text())
    assert data["bad_lines"] == 0 and data["score"]["correct"] == 3
    assert (data["settings"]["feature"], data["settings"]["feature_samples"]) == (feature, samples)
    assert data["settings"]["ratio"] == ratio and len(data["settings"]["gains"]) == 9


# ---------------------------------------------------------------- with the zone classifier


def _weak_plate_log(tmp_path: Path, settings_line: str | None, per_zone: int = 3, seed: int = 21, spoil: int | None = None) -> tuple[Path, int]:
    """A log of knocks on the made-up plate of test_zone_model.py (I3 reads
    low), with the board's plain answers, and its label file. Returns the log
    and the number of knocks the board got right. `spoil`: the FEAT of that
    knock has a `nan` on I6."""
    rng = random.Random(seed)
    lines = ["## recorded with knock_live.py"] + ([f"0.000000\tport\t{settings_line.strip()}"] if settings_line else [])
    truth, right = [], 0
    for n, zone in enumerate([z for z in range(9) for _ in range(per_zone)], start=1):
        amplitudes = knock_amplitudes(zone, rng)
        said = largest(amplitudes)
        right += said == zone
        truth.append(zone)
        feat = protocol.format_feat(n, amplitudes)
        if n == spoil:
            fields = feat.split(",")
            fields[7] = "nan"
            feat = ",".join(fields)
        lines += [f"{n:.6f}\tport\t{protocol.format_hit(said)}", f"{n + 0.003:.6f}\tport\t{feat}"]
    log = tmp_path / "2026-12-17_120000.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.with_suffix(".labels").write_text(" ".join(map(str, truth)) + "\n")
    return log, right


PEAK_LINE = protocol.format_settings("0.2.0", 300.0, 1.05, GAINS, "peak")
EARLY_LINE = protocol.format_settings("0.2.0", 300.0, 1.10, GAINS, "early_rms", 4)


def _replay(tmp_path: Path, log: Path, name: str, *extra: str) -> tuple[str, dict]:
    out = io.StringIO()
    assert evaluate.main(["--replay", str(log), "--out", str(tmp_path / name), "--no-plot", *extra], out=out) == 0
    return out.getvalue(), json.loads((tmp_path / name / f"{log.stem}_score.json").read_text())


def test_replay_with_the_classifier_scores_its_answers_and_keeps_the_boards(tmp_path):
    model = trained(tmp_path)
    log, board_right = _weak_plate_log(tmp_path, PEAK_LINE)
    assert board_right == 24  # the three knocks in zone 3 look largest on another sensor

    plain_text, plain = _replay(tmp_path, log, "plain")
    text, data = _replay(tmp_path, log, "classified", "--classifier", str(model))

    # Without the option nothing is added, and the file is the one of before.
    assert "classifier" not in plain_text
    assert not {"classifier", "score_board", "scored_with"} & set(plain)
    assert set(plain["trials"][0]) == {"target", "predicted", "n", "amplitudes_mg", "saturated"}
    assert plain["format"] == data["format"] == 1 and plain["score"]["correct"] == 24

    # With it: the score is the classifier's, the board's is beside it.
    assert "zone rule: classifier zone_model.json (peak, ? below 40 %)" in text
    assert "27 of 27 knock(s) answered by the classifier" in text
    assert "the board's own answers (HIT lines) for the same knocks: accuracy 88.9 % (24 of 27), not sure 0" in text
    assert data["scored_with"] == "classifier" and data["score_board"] == plain["score"]
    assert data["score"]["correct"] >= 26 and data["score"]["correct"] > data["score_board"]["correct"]
    assert f"({data['score']['correct']} of 27 correct" in text
    info = data["classifier"]
    assert info == {
        "model": "zone_model.json", "trained_for": "peak", "uncertain_below": 0.4,
        "training_files": ["zone_model_train_eval.json"], "off_reason": None,
        "knocks_by_classifier": 27, "knocks_by_board": 0,
    }  # fmt: skip
    assert str(tmp_path) not in json.dumps(info)
    # Every trial keeps both answers; the rest of it is unchanged.
    for with_model, without in zip(data["trials"], plain["trials"]):
        assert {k: with_model[k] for k in without} == without
        assert with_model["by_classifier"] is True and with_model["scored"] == with_model["predicted_classifier"]
        assert len(with_model["classifier_probabilities"]) == 9 and with_model["classifier_note"] == ""
    weak = [t for t in data["trials"] if t["target"] == WEAK_SENSOR]
    assert all(t["predicted"] != WEAK_SENSOR for t in weak) and any(t["predicted_classifier"] == WEAK_SENSOR for t in weak)
    correct = sum(t["scored"] == t["target"] for t in data["trials"])
    assert correct == data["score"]["correct"]


def test_replay_with_a_classifier_of_another_feature_keeps_the_boards_score(tmp_path):
    model = trained(tmp_path)
    log, board_right = _weak_plate_log(tmp_path, EARLY_LINE)
    text, data = _replay(tmp_path, log, "out", "--classifier", str(model))
    reason = "the model was trained on peak, the board sends early_rms samples=4"
    assert f"CLASSIFIER OFF: {reason}." in text and "The score below is the one of the board's own answers." in text
    assert data["scored_with"] == "board (classifier off)" and data["classifier"]["off_reason"] == reason
    assert (data["classifier"]["knocks_by_classifier"], data["classifier"]["knocks_by_board"]) == (0, 27)
    assert data["score"] == data["score_board"] and data["score"]["correct"] == board_right
    assert all(t["scored"] == t["predicted"] and not t["by_classifier"] and t["classifier_note"] == reason for t in data["trials"])
    assert all(t["predicted_classifier"] is None and t["classifier_probabilities"] is None for t in data["trials"])


def test_replay_with_a_classifier_but_no_settings_line_keeps_the_boards_score(tmp_path):
    model = trained(tmp_path)
    log, board_right = _weak_plate_log(tmp_path, None)
    text, data = _replay(tmp_path, log, "out", "--classifier", str(model))
    assert "CLASSIFIER OFF: no settings line from the board yet, so its gains are unknown." in text
    assert data["settings"] is None and data["score"]["correct"] == board_right == data["score_board"]["correct"]
    assert "gains are unknown" in data["classifier"]["off_reason"]


def test_a_knock_with_a_missing_sensor_is_scored_with_the_boards_answer(tmp_path):
    model = trained(tmp_path)
    log, _ = _weak_plate_log(tmp_path, PEAK_LINE, spoil=5)
    text, data = _replay(tmp_path, log, "out", "--classifier", str(model))
    assert "26 of 27 knock(s) answered by the classifier" in text
    assert "1 knock(s) kept the board's answer: no usable amplitude on I6" in text
    assert (data["classifier"]["knocks_by_classifier"], data["classifier"]["knocks_by_board"]) == (26, 1)
    spoiled = data["trials"][4]
    assert spoiled["amplitudes_mg"][6] is None and spoiled["by_classifier"] is False
    assert spoiled["scored"] == spoiled["predicted"] and spoiled["classifier_note"] == "no usable amplitude on I6"
    assert all(t["by_classifier"] for i, t in enumerate(data["trials"]) if i != 4)


def test_cli_with_a_bad_classifier_file(tmp_path, capsys):
    log, _ = _weak_plate_log(tmp_path, PEAK_LINE)
    (tmp_path / "bad.json").write_text("{}")
    out = io.StringIO()
    assert evaluate.main(["--replay", str(log), "--out", str(tmp_path / "o"), "--classifier", str(tmp_path / "bad.json")], out=out) == 2
    assert "bad.json: not a zone model file" in capsys.readouterr().err
    assert evaluate.main(["--replay", str(log), "--out", str(tmp_path / "o"), "--classifier", str(tmp_path / "none.json")], out=out) == 2
    assert not (tmp_path / "o").exists()


def test_guided_session_prints_the_classifiers_answer_and_scores_it(tmp_path):
    import zone_model

    model = zone_model.load(trained(tmp_path))
    rng = random.Random(31)
    hit3, hit0, hit5 = (knock_amplitudes(z, rng) for z in (WEAK_SENSOR, 0, 5))
    broken = list(hit5)
    broken[2] = math.nan
    board3 = largest(hit3)
    guide, stream, out = Guide([WEAK_SENSOR, 0, 5, 8], min_gap_s=0.4), Stream(), io.StringIO()
    items = [
        *_lines((0.1, PEAK_LINE)),
        *_lines((1.0, f"HIT:{board3}"), (1.003, protocol.format_feat(1, hit3))),
        *_lines((1.2, "HIT:1"), (1.203, protocol.format_feat(2, hit0))),  # a bounce: answers nothing
        *_lines((2.0, "HIT:0"), (2.003, protocol.format_feat(3, hit0))),
        *_lines((3.0, "HIT:5"), (3.003, protocol.format_feat(4, broken))),
        *_lines((4.0, "HIT:?")),  # its FEAT never comes
        None,
    ]
    evaluate.run_guided(guide, stream, items, out, classifier=model)
    text = out.getvalue()
    order = [text.index(s) for s in (
        "zone rule: classifier zone_model.json", f"HIT:{board3}  WRONG (asked for 3)", "classifier, zone 3 asked: 3  ok",
        "extra HIT ignored", "HIT:0  ok", "classifier, zone 0 asked: 0  ok",
        "classifier not used (no usable amplitude on I2): the board's answer counts", "HIT:?  not sure", "all zones done",
    )]  # fmt: skip
    assert order == sorted(order) and text.count("classifier, zone") == 2

    report = io.StringIO()
    result = evaluate.finish(guide.trials(), stream, tmp_path / "g", {"source": "test"}, report, plot=False, classifier=model)
    data = json.loads((tmp_path / "g.json").read_text())
    # Classifier: zones 3 and 0 right; zone 5 by the board (right); zone 8 by the board (`?`).
    assert (result.correct, result.uncertain) == (3, 1) and data["score"]["correct"] == 3
    assert data["score_board"]["correct"] == 2 and data["score_board"]["uncertain"] == 1
    assert [t["by_classifier"] for t in data["trials"]] == [True, True, False, False]
    assert data["trials"][3]["classifier_note"] == "no FEAT line for this knock"
    # Without a classifier the same trials give the board's score, as before.
    assert evaluate.finish(guide.trials(), stream, tmp_path / "h", {}, io.StringIO(), plot=False).correct == 2
    assert "classifier" not in json.loads((tmp_path / "h.json").read_text())


def test_guide_answered():
    guide = Guide([4, 6], min_gap_s=0.4)
    first, bounce, second = Knock(1.0, 4), Knock(1.1, 4), Knock(2.0, 1)
    guide.hit(first), guide.hit(bounce), guide.hit(second)
    assert (guide.answered(first), guide.answered(bounce), guide.answered(second)) == (4, None, 6)
    guide.redo()
    assert guide.answered(second) is None and guide.answered(Knock(9.0, 0)) is None
