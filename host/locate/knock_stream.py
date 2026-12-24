"""`locate to-log`: a session of the dataset written out as the lines the
`knock_collect` firmware would have sent for its knocks, with the labels
beside them.

    uv run python -m locate to-log <session> --out <dir>

writes `<dir>/raw.log` and `<dir>/labels.jsonl`, the two files a session of
the recorder starts from. They can be replayed: `locate live --replay
<dir>/raw.log` shows the knocks one after the other, `locate live-eval
--replay <dir>/raw.log` scores a model on them. The use: to run the live
programs on **synthetic** sessions (`locate synth` writes no log), and on a
real session whose `raw.log` is not at hand.

What the log is and is not:

- The sample values are the session's (`kc_protocol.format_knock`, the
  function the simulator and the tests use). The accelerometer values are
  rounded to whole mg, as the firmware sends them; in a synthetic session
  they were fractions, so a feature can differ in its last digits.
- The times are made up: the lines of a knock are spread evenly over
  `LINES_S` (the firmware needs about 0.4 s for a knock, `docs/app/collect.md`),
  `# ready` follows `READY_S` later, and the knocks keep the spacing of the
  session's `t_ms` where that leaves room. Times measured on such a replay
  say how long the laptop computes, not how long the board takes to send.
- A sensor with a missing sample has no rows, as from the firmware. Every
  knock is sent with the flags `ok`; the labels cover the accepted knocks.
- A log made from a synthetic session says so in its first lines and in
  `labels.jsonl`.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

import kc_protocol as kp
import kc_store as ks
import knockset
import sources

#: Time over which the lines of one knock are spread, seconds.
LINES_S = 0.4
#: `# ready` comes this long after the knock's last line.
READY_S = 0.3
#: Shortest time from one knock's first line to the next one's.
MIN_PERIOD_S = LINES_S + READY_S + 0.1
SYNTHETIC_MARK = "SYNTHETIC"


def write_log(session: Path | str, out: Path | str, limit: int | None = None) -> dict:
    """Write `raw.log` and `labels.jsonl` for one session directory into
    `out`. With `limit`, only the first so many knocks. Returns counts and
    the two paths."""
    session, out = Path(session), Path(out)
    knocks = knockset.load([session], accepted_only=False)
    synthetic = knocks.synthetic
    out.mkdir(parents=True, exist_ok=True)
    log_path, labels_path = out / ks.RAW_LOG, out / ks.JOURNAL
    for path in (log_path, labels_path):
        if path.exists():
            raise ValueError(f"{path.name} exists already in {out.name}: give an empty directory")
    settings = kp.Settings(
        "synthetic" if synthetic else "to-log", imu_pre=knocks.imu_pre, imu_post=knocks.imu_post,
        piezo_pre=knocks.piezo_pre, piezo_post=knocks.piezo_post, imu_hz=knocks.imu_hz, piezo_hz=knocks.piezo_hz,
    )  # fmt: skip
    kind = f"{SYNTHETIC_MARK} knocks (generated, not recorded)" if synthetic else "recorded knocks" if synthetic is False else "knocks of a session that does not tell whether it was recorded"
    log = ks.RawLog(log_path, 0.0, program=f"locate to-log from session {session.name}: {kind}; the times are made up")
    journal = ks.Journal(labels_path)
    journal.append({"ev": "note", "synthetic": synthetic, "session": session.name, "text": f"labels of a log written by locate to-log: {kind}"})
    log.write(sources.Line(0.0, "file", settings.line()))
    log.write(sources.Line(0.05, "file", "# ready"))
    count = len(knocks) if limit is None else min(limit, len(knocks))
    t = 0.5
    labelled = 0
    for j in range(count):
        if j:
            gap = (int(knocks.t_ms[j]) - int(knocks.t_ms[j - 1])) / 1000.0
            t += max(gap, MIN_PERIOD_S)
        missing = tuple(int(k) for k in np.flatnonzero(~np.isfinite(knocks.imu_mg[j]).all(axis=(1, 2))))
        lines = kp.format_knock(int(knocks.knock_n[j]), str(knocks.src[j]), int(knocks.t_ms[j]), settings, knocks.imu_mg[j], knocks.piezo[j], "ok", missing)
        first = None
        for i, text in enumerate(lines):
            index = log.write(sources.Line(t + LINES_S * i / (len(lines) - 1), "file", text))
            first = index if first is None else first
        log.write(sources.Line(t + LINES_S + READY_S, "file", "# ready"))
        if bool(knocks.accepted[j]):
            assert first is not None
            label = ks.Label(
                first, int(knocks.knock_n[j]), 0, max(int(knocks.point_id[j]), 0), float(knocks.xy_cm[j, 0]), float(knocks.xy_cm[j, 1]),
                float(knocks.host_time[j]), ks.ACCEPTED, True,
            )  # fmt: skip
            journal.append(label.entry())
            labelled += 1
    log.close()
    journal.close()
    return {"session": session.name, "synthetic": synthetic, "knocks": count, "labelled": labelled, "log": log_path, "labels": labels_path}
