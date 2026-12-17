# Results of the applications

Result files of runs on the board that the report and the slides quote. The
logs and label files of the sessions are larger and stay in `data/live/`,
which git ignores.

| File | What it is |
|---|---|
| `2026-12-16_152935_eval.json` | Benchmark 1, first evaluation on the assembled plate, 16 December 2026, 15:29: the result file of `host/live/evaluate.py`. 90 knocks on the sensor marks, 10 per zone in shuffled order. It holds the settings the board reported (firmware 0.1.0, peak feature, trigger 300 mg, ratio 1.05, the gains), the score (84 right, 4 not sure, 2 wrong) and every knock: asked zone, reported zone (`null` = not sure) and the nine values c_i · A_i |
| `2026-12-16_152935_eval.png` | The plot `evaluate.py` wrote with it: knocked zone against reported zone. Unchanged |

**Changed before committing:** the JSON's fields `log` and `labels` held the
full path of the session's log and label file on the recording machine. Both
are reduced to the bare file name; nothing else in the file was changed.
`slides/progress-1/tools/build_numbers.py` counts the knocks again, compares
with the stated score, and refuses a file whose two fields hold a path.

A new evaluation goes here under its own time stamp, with the same two
fields reduced in the same way.
