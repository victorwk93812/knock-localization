# media/

Files the final deck shows when they exist. Nothing here is needed for the
deck to load: each missing file leaves a marked placeholder (or, for the
video, nothing).

- `b2/`: written by `tools/import_b2.py`, never by hand.
  - `cdf_leave-points-out.png`, `heatmap_leave-points-out.png`,
    `scatter_leave-points-out.png`: from `locate evaluate` (slide 21).
  - `live_eval_map.png`, `live_eval_hist.png`: from `locate live-eval`
    (backup slide "Benchmark 2 live").
  - `tools/import_b2.py --clear` removes them, together with `data/b2/`.
- `demo.mp4`: a recording of the live demo, shown on slide 22 if present.

Photos are shared with the progress deck: they live in
`slides/progress-1/media/photos/` (see its README for the names and the
16 : 9 format).
