"""The numbers on the slides are the numbers in the logs and the docs.

    python3 -m pytest slides/progress-1/tests -q

Three kinds of check:

* extraction: values read from the bench logs are the ones the logs print
  (typed here once, by reading the logs, so a parser that drifts is caught);
* arithmetic: every computed value agrees with the value the docs quote;
* wiring: the files on disk are fresh and every {{key}} on a slide exists.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import pytest

DECK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DECK / "tools"))

import build_numbers as bn  # noqa: E402


@pytest.fixture(scope="module")
def results() -> dict:
    return bn.build()


# ---- extraction from the logs ---------------------------------------------


def test_t02_scan(results):
    t02 = results["logs"]["t02"]
    assert t02["result"] == "PASS"
    assert (t02["channels_ok"], t02["channels"]) == (8, 8)
    assert t02["mux_address"] == "0x70"
    assert t02["chip_ids"] == ["0xd1"]
    assert t02["i8_at_0x69"] and t02["0x68_absent_when_off"]
    assert t02["bus_hz"] == 400_000


def test_t03_soak(results):
    t03 = results["logs"]["t03"]
    assert t03["result"] == "PASS"
    assert (t03["transfers"], t03["seconds"], t03["per_second"]) == (1_000_000, 156, 6400)
    assert t03["errors"] == 0 and t03["bus_recoveries"] == 0


def test_t04_throughput(results):
    t04 = results["logs"]["t04"]
    assert t04["result"] == "PASS"
    assert (t04["loop_min_us"], t04["loop_avg_us"], t04["loop_max_us"]) == (13208, 14361, 19357)
    assert (t04["period_ms"], t04["duration_s"], t04["rounds"]) == (20, 600, 29999)
    assert (t04["dev_min_pct"], t04["dev_max_pct"]) == (-2.84, 1.28)
    assert (t04["max_fifo_level"], t04["overflows"], t04["i2c_errors"]) == (15, 0, 0)
    assert t04["sensors_with_no_frames"] == []
    assert len(t04["frames"]) == 9


def test_t05_rates(results):
    t05 = results["logs"]["t05"]
    # The log ends in FAIL (one saturated knock on a loose module); only its
    # rate part is valid on the breadboard, which is what slide 9 says.
    assert t05["result"] == "FAIL"
    assert (t05["rate_min"], t05["rate_max"], t05["limit_pct"]) == (388.5, 405.0, 4)
    assert (t05["knocks"], t05["saturated_knocks"]) == (41, 1)
    assert (t05["worst_peak_g"], t05["worst_sensor"]) == (23.09, "I6")
    for rate in t05["rates"].values():
        assert abs(rate / 400 - 1) <= t05["limit_pct"] / 100


def test_t06_noise(results):
    t06 = results["logs"]["t06"]
    assert t06["result"] == "PASS"
    assert (t06["median_mg"], t06["noisiest"], t06["noisiest_mg"]) == (4.51, "I1", 4.76)
    assert (t06["threshold_mg"], t06["table_reference_mg"]) == (22.6, 3.23)
    # the threshold the firmware suggests is five times the median
    assert t06["threshold_mg"] == pytest.approx(5 * t06["median_mg"], abs=0.06)


def test_first_runs(results):
    old4, old5 = results["logs"]["t04_first"], results["logs"]["t05_first"]
    assert old4["result"] == "PASS" and old4["sensors_with_no_frames"] == ["I2"]
    assert old5["result"] == "PASS"
    assert (old5["i2c_errors"], old5["first_knock_without_data"]) == (57, 18)


def test_status_values(results):
    t09 = results["status"]["t09"]
    assert t09["before_mv"] == [1048, 1050, 1010, 1032]
    assert t09["after_mv"] == [1538, 1538, 1526, 1525]
    assert t09["after_counts"] == [1908.1, 1908.4, 1894.3, 1893.2]
    assert t09["fitted_c_pf"] == 5.7
    assert results["status"]["t00"]["piezo_mv"] == [1594, 1601]
    assert t09["charger"]["false_triggers"] == 22


def test_a_changed_source_sentence_is_an_error(monkeypatch, tmp_path):
    changed = tmp_path / "STATUS.md"
    changed.write_text(bn.STATUS.read_text(encoding="utf-8").replace("fitted to the measurement", "estimated"), encoding="utf-8")
    monkeypatch.setattr(bn, "STATUS", changed)
    with pytest.raises(bn.SourceError, match="fitted capacitance"):
        bn.parse_status()


# ---- arithmetic against the values the docs quote --------------------------


def test_bus_budget(results):
    c, design = results["calc"], results["design"]
    assert c["bus_payload_bytes_per_s"] == 9 * 400 * 6 == 21_600
    assert c["bus_payload_pct"] == pytest.approx(48.6)
    assert c["bus_payload_pct_800hz"] == pytest.approx(97.2)
    # The proposal's estimate includes addressing, so it lies above the bare
    # payload; the measured round (t04) lies at or just above it.
    lo, hi = design["bus_load_pct_estimate"]
    assert c["bus_payload_pct"] < lo <= c["loop_avg_pct_of_period"] <= hi + 5
    assert (c["fifo_frames"], c["fifo_ms"]) == (design["fifo_frames"], design["fifo_ms"]) == (170, 425)


def test_front_end(results):
    c, design, t09 = results["calc"], results["design"], results["status"]["t09"]
    assert c["vmid_v"] == pytest.approx(design["vmid_v"])
    assert round(c["divider_ua"]) == t09["divider_ua_quoted"] == 165
    for computed, quoted in zip(c["highpass_hz"], t09["highpass_hz_quoted"]):
        assert computed == pytest.approx(quoted, abs=1.0)
    assert round(c["lowpass_khz"]) == design["filter_corner_khz_quoted"] == 16
    assert c["diode_drop_v"] == pytest.approx(0.65)
    assert c["spike_ma"] == pytest.approx((30 - 3.95) / 10, abs=1e-9)


def test_adc_loading(results):
    c, t09 = results["calc"], results["status"]["t09"]
    assert round(c["r_adc_mohm"], 2) == t09["r_adc_mohm_quoted"] == 1.75
    # the capacitance was fitted to the first measurement ...
    assert min(t09["before_mv"]) <= 1e3 * c["idle_before_v"] <= max(t09["before_mv"]) + 1
    # ... and predicts the second one, which is the test of the model
    assert min(t09["after_mv"]) <= 1e3 * c["idle_after_v"] <= max(t09["after_mv"])
    assert round(c["idle_after_v"], 2) == 1.54
    centre, tolerance = t09["idle_limit_counts"]
    assert abs(c["idle_after_counts"] - centre) < tolerance
    for counts, mv in zip(t09["after_counts"], t09["after_mv"]):
        assert counts * c["mv_per_count"] == pytest.approx(mv, abs=1.0)
        assert abs(counts - centre) < tolerance


def test_quantization_floor(results):
    # closed form for a unit square: (sqrt 2 + asinh 1) / 6
    assert bn.mean_distance_to_centre(1, 1) == pytest.approx((math.sqrt(2) + math.asinh(1)) / 6, abs=1e-6)
    assert round(results["calc"]["floor_cm"], 1) == results["design"]["floor_cm_quoted"] == 3.2


def test_latency_budget(results):
    lat, design = results["calc"]["latency"], results["design"]
    parts = lat["window_after_ms"] + lat["period_ms"] + lat["loop_max_ms"] + lat["hit_line_ms"]
    assert lat["known_ms"] == pytest.approx(parts)
    assert lat["known_ms"] + lat["left_for_host_ms"] == pytest.approx(design["latency_criterion_ms"])
    assert lat["loop_max_ms"] < lat["period_ms"]


def test_ratio_guard(results):
    for row in results["calc"]["guard"].values():
        r, s, d = row["r"], row["spacing_cm"], row["accept_within_cm"]
        assert math.sqrt((s - d) / d) == pytest.approx(r)
        assert row["uncertain_band_cm"] == pytest.approx(s - 2 * d)
        assert 0 < d < s / 2


# ---- wiring -----------------------------------------------------------------


def test_files_on_disk_are_fresh(results):
    on_disk = json.loads((DECK / "data" / "results.json").read_text(encoding="utf-8"))
    assert on_disk == json.loads(json.dumps(results)), "run tools/build_numbers.py"
    tex = (bn.REPO / "figures" / "numbers.tex").read_text(encoding="utf-8")
    assert tex == bn.numbers_tex(results["display"]), "run tools/build_numbers.py, then figures/build.py"


def test_every_placeholder_has_a_value(results):
    html = (DECK / "index.html").read_text(encoding="utf-8")
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)  # the header comment explains {{key}}
    keys = set(re.findall(r"\{\{\s*([\w.]+)\s*\}\}", html))
    assert keys, "the slides use no {{key}} at all"
    missing = sorted(keys - set(results["display"]))
    assert not missing, f"no value for {missing}"
    assert all(isinstance(v, str) and v for v in results["display"].values())


def test_tables_and_test_list(results):
    tables = results["tables"]
    assert [t["id"] for t in tables["tests"]] == [f"T{k}" for k in range(1, 15)]
    assert set(results["tests"]) == {t["id"] for t in tables["tests"]}
    assert {s["state"] for s in results["tests"].values()} <= {"pass", "part", "run", "todo"}
    assert len(tables["overview"]) == 5 and len(tables["pins"]) >= 6 and len(tables["bom"]) >= 15
    # nothing that is not finished may be marked as passed
    passed = {k for k, s in results["tests"].items() if s["state"] == "pass"}
    assert passed == {"T2", "T3", "T4"}


def test_no_result_is_claimed_for_benchmark_1(results):
    html = (DECK / "index.html").read_text(encoding="utf-8")
    assert html.count("TODO after first run") >= 2
    assert not [k for k in results["display"] if re.search(r"accuracy|latency", k) and not k.startswith("design.")]
