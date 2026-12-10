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


def test_t09_piezo_front_end(results):
    t09, later = results["logs"]["t09"], results["logs"]["t09_pass"]
    # the reference run was stopped by hand: no RESULT line, all idle checks pass
    assert t09["result"] is None and later["result"] == "PASS"
    assert (t09["idle_checks_passed"], t09["idle_checks"]) == (8, 8)
    assert t09["sample_rate"] == 100_006
    assert t09["idle_counts"] == [1908.2, 1908.5, 1894.3, 1893.3]
    assert t09["idle_mv"] == [1538, 1538, 1526, 1525]
    assert t09["idle_rms"] == [2.47, 2.48, 1.03, 2.43]
    assert (t09["knocks"], later["knocks"]) == (13, 7)
    centre, tolerance = t09["idle_limit_counts"]
    assert all(abs(c - centre) < tolerance for c in t09["idle_counts"] + later["idle_counts"])
    assert max(t09["idle_rms"] + later["idle_rms"]) < t09["rms_limit_counts"] == 8


def test_first_runs(results):
    old4, old5 = results["logs"]["t04_first"], results["logs"]["t05_first"]
    assert old4["result"] == "PASS" and old4["sensors_with_no_frames"] == ["I2"]
    assert old5["result"] == "PASS"
    assert (old5["i2c_errors"], old5["first_knock_without_data"]) == (57, 18)


def test_recovery_run_of_9_december(results):
    last = results["logs"]["t05_last"]
    assert last["result"] == "PASS"
    assert (last["i2c_errors"], last["bus_recoveries"]) == (3, 1)
    assert last["back_in_service"] == {"I4": 1.05, "I3": 2.35}
    assert results["display"]["last.t05_sensors"] == "I4 and I3"
    assert results["display"]["last.t05_back_s"] == "1.05 and 2.35"


def test_status_values(results):
    t09 = results["status"]["t09"]
    assert t09["before_mv"] == [1048, 1050, 1010, 1032]
    assert t09["after_mv"] == [1538, 1538, 1526, 1525]
    assert t09["after_counts"] == [1908.1, 1908.4, 1894.3, 1893.2]
    # a range, and one value per network: STATUS.md no longer gives one capacitance
    assert (t09["c_pf_range"], t09["r_adc_mohm_range"]) == (["5", "6"], ["1.7", "2"])
    assert (t09["c_first_network_pf"], t09["c_present_network_pf"]) == (4.9, 5.9)
    assert results["status"]["t00"]["piezo_mv"] == [1594, 1601]
    assert t09["charger"]["false_triggers"] == 22


def test_t09_page_values(results):
    page, t09 = results["t09_page"], results["status"]["t09"]
    # the page and STATUS.md state the same ranges, measurements and fits
    assert (page["c_pf_range"], page["r_adc_mohm_range"]) == (t09["c_pf_range"], t09["r_adc_mohm_range"])
    assert page["measured_first_mv"] == t09["before_mv"]
    assert (page["fit_first"]["c_pf"], page["fit_present"]["c_pf"]) == (t09["c_first_network_pf"], t09["c_present_network_pf"])
    assert (page["c_pf"], page["r_adc_mohm"]) == (5.7, 1.75)
    assert (page["first_estimate_v"], page["full_model_first_v"], page["full_model_present_v"]) == (1.05, 0.98, 1.54)
    assert (page["fit_first"]["r_adc_mohm"], page["fit_present"]["r_adc_mohm"]) == (2.04, 1.68)


def test_a_changed_source_sentence_is_an_error(monkeypatch, tmp_path):
    changed = tmp_path / "STATUS.md"
    changed.write_text(bn.STATUS.read_text(encoding="utf-8").replace("fitted to the measurements", "estimated"), encoding="utf-8")
    monkeypatch.setattr(bn, "STATUS", changed)
    with pytest.raises(bn.SourceError, match="fitted capacitance"):
        bn.parse_status()


def test_a_changed_label_on_the_t09_page_is_an_error(monkeypatch, tmp_path):
    # the slide calls 1.05 V an estimate because the page does; if the page
    # stops doing so, the slide must be looked at again
    changed = tmp_path / "t09_piezo_dc.md"
    changed.write_text(bn.T09_PAGE.read_text(encoding="utf-8").replace("**First estimate.**", "**Model.**"), encoding="utf-8")
    monkeypatch.setattr(bn, "T09_PAGE", changed)
    with pytest.raises(bn.SourceError, match="first estimate"):
        bn.parse_t09_page()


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
    c, t09, page = results["calc"], results["status"]["t09"], results["t09_page"]
    d = results["display"]
    # the log of the later run shows the same levels as the notes in STATUS.md
    assert results["logs"]["t09"]["idle_mv"] == t09["after_mv"]
    # R = 1 / (f C): the page's working value, and the range of both documents
    assert round(c["r_adc_mohm"], 2) == page["r_adc_mohm"] == 1.75
    assert [f"{r:.1f}".removesuffix(".0") for r in c["r_adc_mohm_range"]] == t09["r_adc_mohm_range"]
    assert float(t09["c_pf_range"][0]) <= page["c_pf"] <= float(t09["c_pf_range"][1])
    # first estimate: the bias resistor alone. It lands on the measurement
    # because the capacitance was taken from it; it is not a prediction.
    assert round(c["idle_first_estimate_v"], 2) == page["first_estimate_v"] == 1.05
    assert min(t09["before_mv"]) <= 1e3 * c["idle_first_estimate_v"] <= max(t09["before_mv"]) + 1
    # full model, same capacitance: below every reading of the first network ...
    assert round(c["idle_before_v"], 2) == page["full_model_first_v"] == 0.98
    assert 1e3 * c["idle_before_v"] < min(t09["before_mv"])
    assert round(c["idle_before_mean_v"], 3) == page["measured_first_mean_v"] == 1.035
    below = 100 * (1 - c["idle_before_v"] / c["idle_before_mean_v"])
    assert round(below) == page["full_model_first_below_pct"] == 6
    # ... and inside the readings of the present one
    assert round(c["idle_after_v"], 2) == page["full_model_present_v"] == 1.54
    assert min(t09["after_mv"]) <= 1e3 * c["idle_after_v"] <= max(t09["after_mv"])
    # the page converts with 4096 counts for 3.3 V, the script with 4095
    assert c["idle_after_counts"] == pytest.approx(page["full_model_present_counts"], abs=1.0)
    centre, tolerance = t09["idle_limit_counts"]
    assert abs(c["idle_after_counts"] - centre) < tolerance
    for counts, mv in zip(t09["after_counts"], t09["after_mv"]):
        assert counts * c["mv_per_count"] == pytest.approx(mv, abs=1.0)
        assert abs(counts - centre) < tolerance
    # the full model fitted to each network separately: one capacitance does
    # not fit both, and the working value lies between the two fits
    assert round(c["r_adc_fit_first_mohm"], 2) == page["fit_first"]["r_adc_mohm"]
    assert round(c["r_adc_fit_present_mohm"], 2) == page["fit_present"]["r_adc_mohm"]
    assert round(c["c_fit_first_pf"], 1) == t09["c_first_network_pf"]
    assert round(c["c_fit_present_pf"], 1) == t09["c_present_network_pf"]
    assert c["c_fit_first_pf"] < page["c_pf"] < c["c_fit_present_pf"]
    # what the slide and the figure print
    assert (d["adc.first_estimate_v"], d["adc.before_model_v"], d["adc.after_model_v"]) == ("1.05", "0.98", "1.54")
    assert (d["adc.c_range"], d["adc.r_range"], d["adc.c_first_pf"], d["adc.c_now_pf"]) == ("5–6", "1.7–2", "4.9", "5.9")


def test_slide_and_figure_label_the_adc_values(results):
    # 1.05 V is an estimate, 0.98 V and 1.54 V come from the full model: the
    # slide and the figure must not call the estimate a model value
    html = (DECK / "index.html").read_text(encoding="utf-8")
    slide = html.split('<section id="loading">')[1].split("</section>")[0]
    assert "{{adc.first_estimate_v}}" in slide and "{{adc.before_model_v}}" in slide and "{{adc.after_model_v}}" in slide
    assert "is fitted to the first measurement" not in slide
    fig = (bn.REPO / "figures" / "adc-loading.tex").read_text(encoding="utf-8")
    assert r"first estimate \numFirstEstimate" in fig
    assert r"full model \numBeforeModel" in fig and r"full model \numAfterModel" in fig
    assert not re.search(r"(?<!full )model \\num", fig)
    # and the note that called the model inconsistent is gone with the cause
    assert "VERIFY" not in slide


def test_quantization_floor(results):
    # closed form for a unit square: (sqrt 2 + asinh 1) / 6
    assert bn.mean_distance_to_centre(1, 1) == pytest.approx((math.sqrt(2) + math.asinh(1)) / 6, abs=1e-6)
    assert round(results["calc"]["floor_cm"], 1) == results["design"]["floor_cm_quoted"] == 3.2


def test_latency_budget_of_the_firmware(results):
    lat = results["calc"]["latency"]
    fw = results["benchmark1"]["firmware"]
    quoted = fw["latency_quoted_ms"]
    # the parts, redone here, are the ones docs/app/benchmark1.md lists ...
    assert lat["rest_of_window_ms"] == quoted["rest_of_window"] == 37.5
    assert lat["sensor_skew_max_ms"] == quoted["sensor_skew_max"] == 2.5
    assert lat["wait_for_round_max_ms"] == quoted["wait_for_round_max"] == 20
    assert round(lat["hit_line_ms"], 2) == quoted["hit_line"] == 0.07
    assert fw["window_after_ms"] == quoted["rest_of_window"]
    # the proposal gives the same window: 4 samples before, 16 from the trigger on
    design = results["design"]
    assert design["accel_window_ms"] == [-10, fw["window_after_ms"]]
    before, after = design["accel_window_samples"]
    assert (before, after) == (4, 16)
    assert design["accel_window_ms"] == [-before * 2.5, (after - 1) * 2.5]
    # ... and their sums are its totals, to the millisecond it rounds to
    assert lat["firmware_best_ms"] == pytest.approx(quoted["best"], abs=0.5)
    assert lat["firmware_worst_ms"] == pytest.approx(quoted["worst"], abs=1.0)
    assert quoted["best"] < quoted["typical"] < quoted["worst"] < results["design"]["latency_criterion_ms"]
    assert lat["loop_max_ms"] < lat["wait_for_round_max_ms"]
    d = results["display"]
    assert (d["lat.fw_best"], d["lat.fw_worst"], d["lat.host_median"]) == ("51", "80", "4–5")


def test_benchmark_1_is_written_but_has_not_run(results):
    b1 = results["benchmark1"]
    assert b1["firmware"]["run_on_hardware"] is False and b1["host"]["run_on_hardware"] is False
    assert b1["host"]["latency_measured_with_display"] is False
    assert (b1["firmware"]["trigger_mg"], b1["firmware"]["guard_ratio"]) == (300.0, 1.3)
    lo, hi = results["design"]["guard_r"]
    assert lo <= b1["firmware"]["guard_ratio"] <= hi


def test_arrival_time_geometry(results):
    dil = results["calc"]["dilution"]
    # a knock at the centre of four discs at the corners of a square: the
    # unit vectors are (±1, ±1)/√2, so GᵀG = diag(2, 2, 4) and the factor is 1
    square = [(-1, 1), (1, 1), (1, -1), (-1, -1)]
    assert bn.dilution(0, 0, square) == pytest.approx(1.0)
    assert dil["points"] == results["design"]["test_points"] == 35
    assert round(dil["median_first"], 1) == 8.2   # the report's value for the first layout
    assert dil["first_xy_cm"] == pytest.approx([5, 10 / 3])
    # the first positions as the proposal words them
    assert [float(v) for v in results["design"]["piezo_xy_first_cm"]] == pytest.approx(dil["first_xy_cm"], abs=0.005)
    # the decided positions; a later move changes this value, and this line with it
    if dil["now_xy_cm"] == [13.0, 5.0]:
        assert round(dil["median_now"], 2) == 1.55


def test_piezo_positions_are_defined_once(results):
    # No value is typed here on purpose: moving the discs is one edit, of
    # \pzx and \pzy in figures/plate-layout.tex, and nothing else follows by hand.
    tex = bn.PLATE_FIGURE.read_text(encoding="utf-8")
    x = re.search(r"\\newcommand\\pzx\{([\d.]+)\}", tex).group(1)
    y = re.search(r"\\newcommand\\pzy\{([\d.]+)\}", tex).group(1)
    assert results["layout"]["piezo_xy_cm"] == [x, y]
    assert results["display"]["plate.piezo_xy"] == f"(±{x}, ±{y})"
    assert results["calc"]["dilution"]["now_xy_cm"] == [float(x), float(y)]
    # the proposal states the same positions as the figure
    assert results["design"]["piezo_xy_cm"] == [x, y] == results["layout"]["piezo_xy_cm_proposal"]
    # the figure draws the discs from the two macros and from nothing else
    body = tex.split(r"\begin{document}")[1]
    assert r"\sx*\pzx, \sy*\pzy" in body
    assert len(re.findall(r"\\newcommand\\pz[xy]\{", tex)) == 2
    # no slide types the position: it comes through {{plate.piezo_xy}}
    html = (DECK / "index.html").read_text(encoding="utf-8")
    assert f"±{x}, ±{y}" not in html and "{{plate.piezo_xy}}" in html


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
    assert passed == {"T2", "T3", "T4", "T9"}


def test_no_result_is_claimed_for_benchmark_1(results):
    html = (DECK / "index.html").read_text(encoding="utf-8")
    assert html.count("TODO after first run") >= 2
    assert not [k for k in results["display"] if re.search(r"accuracy|latency", k) and not k.startswith("design.")]
