"""Tests for collect/kc_figures.py: the figures of the Benchmark 2 guide are
made headless, from the recorder's own point list, and the guide's table of
points is the one the code prints."""

from __future__ import annotations

import io
import os
from pathlib import Path

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

import numpy as np  # noqa: E402

import kc_figures  # noqa: E402
import kc_session as cs  # noqa: E402
import kc_store as ks  # noqa: E402

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "app" / "benchmark2-guide.md"
PNG = b"\x89PNG\r\n\x1a\n"


def test_guide_figures_are_written_headless(tmp_path):
    out = io.StringIO()
    rc = kc_figures.main(
        ["guide", "--out", str(tmp_path), "--only", "overview,plate,print,window,knock", "--window-knocks", "7"], out=out
    )
    assert rc == 0, out.getvalue()
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == [
        "b2-guide-knock.png", "b2-guide-overview.png", "b2-guide-plate-1to1-a3.pdf", "b2-guide-plate-1to1-a4x2.pdf",
        "b2-guide-plate.png", "b2-guide-window-knock.png", "b2-guide-window-label.png",
    ]  # fmt: skip
    for path in tmp_path.iterdir():
        data = path.read_bytes()
        assert data.startswith(b"%PDF" if path.suffix == ".pdf" else PNG), path.name
        assert 2_000 < len(data) < 300_000, f"{path.name}: {len(data)} bytes"
        # No path of this machine in a file that is committed.
        assert str(Path.home()).encode() not in data and str(tmp_path).encode() not in data, path.name
    assert out.getvalue().count("wrote ") == 7


def test_evaluation_figures_come_from_locate_on_synthetic_data(tmp_path):
    written = kc_figures.eval_figures(tmp_path / "img", preset="small", methods="floor,b1,2a", work_dir=tmp_path / "work")
    assert [p.name for p in written] == ["b2-guide-eval-heatmap.png", "b2-guide-eval-cdf.png", "b2-guide-eval-scatter.png"]
    assert all(p.read_bytes().startswith(PNG) for p in written)
    assert "SYNTHETIC" in (tmp_path / "work" / "locate" / "results.md").read_text()


def test_unknown_figure_is_an_error(tmp_path, capsys):
    assert kc_figures.main(["guide", "--out", str(tmp_path), "--only", "plate,nothing"]) == 2
    assert "unknown figure(s) nothing" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_points_table_is_the_recorders_list_and_the_one_in_the_guide():
    table = kc_figures.points_markdown()
    rows = table.splitlines()[2:]
    points = cs.default_points()
    assert len(rows) == len(points) == 35
    cells = [[c.strip() for c in row.strip("|").split("|")] for row in rows]
    for index, (row, point) in enumerate(zip(cells, points)):
        assert int(row[0]) == index == int(point.id)
        assert float(row[1].replace("\N{MINUS SIGN}", "-")) == point.x_cm and float(row[2].replace("\N{MINUS SIGN}", "-")) == point.y_cm
        assert float(row[3]) == point.x_cm + 15 and float(row[4]) == point.y_cm + 10
    assert cells[0][5] == "I7" and cells[17][5] == "I8" and cells[34][5] == "I3"
    assert table in GUIDE.read_text(encoding="utf-8"), "docs/app/benchmark2-guide.md: paste the output of `kc_figures.py points`"


def test_knock_plot_of_a_session(tmp_path, capsys):
    bench = kc_figures.SimBench(tmp_path / "20261222-101500_main")
    bench.knock_until(3)
    bench.session.close(bench.clock.now)
    with np.load(bench.session.directory / ks.NPZ) as data:
        assert len(data["accepted"]) == 3
    assert kc_figures.main(["knock", str(bench.session.directory)]) == 0
    assert "knock-row2.png" in capsys.readouterr().out
    assert (bench.session.directory / "knock-row2.png").read_bytes().startswith(PNG)
    assert kc_figures.main(["knock", str(bench.session.directory), "--row", "0", "--out", str(tmp_path / "k.png")]) == 0
    assert (tmp_path / "k.png").exists()
    assert kc_figures.main(["knock", str(bench.session.directory), "--row", "9"]) == 2
    assert "rows 0 to 2" in capsys.readouterr().err
