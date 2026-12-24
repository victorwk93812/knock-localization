"""The numbers on the slides are the numbers in the logs and the docs.

    python3 -m pytest slides/final/tests -q

The checks of the progress deck (slides/progress-1/tests), carried over to
this deck's own builder, and the checks of the final deck's new numbers:
the acquisition paths, the idle recording, t10, the Benchmark 1 runs, the
figures of the final deck, and the import of the Benchmark 2 results.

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
from statistics import median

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
    # rate part is valid on the breadboard, which is what slide 8 says.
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


def test_firmware_page_and_the_board_agree(results):
    # docs/app/benchmark1.md: the default build is the demo configuration,
    # and the early RMS is behind a switch that is off and has not run
    fw, now = results["benchmark1"]["firmware"], results["manual"]["board_now"]
    assert fw["default_feature"] == "peak"
    assert (fw["trigger_mg"], fw["guard_ratio"]) == (now["thr_mg"], now["ratio"]) == (300.0, 1.05)
    assert fw["gains_peak"] == now["gains"]
    early = fw["early_rms"]
    assert early["default"] is False and early["run_on_the_board"] is False
    assert (early["samples"], early["window_ms"], early["guard_ratio"], early["gains"]) == (4, 10, 1.1, "all 1.0")
    assert early["samples"] == results["manual"]["feature_study"]["early_window_samples"]
    assert results["benchmark1"]["host"]["latency_measured_with_display"] is False
    # the ratio on the board is below the range the proposal expected
    assert now["ratio"] < results["design"]["guard_r"][0]
    # the page and data/manual.json state the same counts for the ten recordings
    page, study = early["study_as_the_page_states_it"], results["manual"]["feature_study"]
    assert page["knocks"] == study["knocks"] == 200
    assert (page["peak_whole_window"], page["energy_first_4_samples"]) == (study["correct"]["peak_whole_window"], study["correct"]["energy_first_4_samples"])
    assert page["guard"] == {k: study["energy_guard"][k] for k in ("ratio", "correct", "uncertain", "wrong")}


def test_a_changed_status_of_the_early_rms_is_an_error(monkeypatch, tmp_path):
    # the slides say the early RMS showed no clear advantage on the board
    # because the page does; when the page says otherwise, slide 14 must be looked at
    changed = tmp_path / "benchmark1.md"
    changed.write_text(bn.FIRMWARE_DOC.read_text(encoding="utf-8").replace("showed **no clear advantage**", "was better"), encoding="utf-8")
    monkeypatch.setattr(bn, "FIRMWARE_DOC", changed)
    with pytest.raises(bn.SourceError, match="status of the early RMS"):
        bn.parse_benchmark1()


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


def test_every_placeholder_has_a_value(results):
    html = (DECK / "index.html").read_text(encoding="utf-8")
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)  # the header comment explains {{key}}
    keys = set(re.findall(r"\{\{\s*([\w.]+)\s*\}\}", html))
    assert keys, "the slides use no {{key}} at all"
    missing = sorted(keys - set(results["display"]))
    # b2r.* and b2l.* exist once tools/import_b2.py has imported results; until
    # then their slide parts carry data-needs and js/deck.js removes them first
    waiting = {"b2r.": results["b2"]["evaluate"] is None, "b2l.": results["b2"]["live_eval"] is None}
    missing = [k for k in missing if not any(k.startswith(p) and w for p, w in waiting.items())]
    assert not missing, f"no value for {missing}"
    assert all(isinstance(v, str) and v for v in results["display"].values())


def test_tables_and_test_list(results):
    tables = results["tables"]
    assert [t["id"] for t in tables["tests"]] == [f"T{k}" for k in range(1, 15)]
    assert set(results["tests"]) == {t["id"] for t in tables["tests"]}
    assert {s["state"] for s in results["tests"].values()} <= {"pass", "part", "run", "todo", "fail"}
    assert len(tables["overview"]) == 5 and len(tables["pins"]) >= 6 and len(tables["bom"]) >= 15
    # nothing that is not finished may be marked as passed: T5 and T6 passed
    # on the plate on 16 December, T7 ran and did not meet its criterion
    passed = {k for k, s in results["tests"].items() if s["state"] == "pass"}
    assert passed == {"T2", "T3", "T4", "T5", "T6", "T9"}


def test_open_slots_say_what_they_wait_for(results):
    html = (DECK / "index.html").read_text(encoding="utf-8")
    assert "TODO after first run" not in html
    slots = re.findall(r'class="todo-slot[^"]*"[^>]*>([^<]*)<', html)
    assert slots and all(slot.startswith(("Not run yet", "Not imported yet")) for slot in slots)
    # the latency is still not measured: no value for it apart from the budget
    assert not [k for k in results["display"] if "latency" in k and not k.startswith("design.")]


# ---- the assembled plate, 16 December 2026 ------------------------------------


def test_plate_logs(results):
    plate = results["plate"]
    t02, t05, t06, t09 = plate["t02"], plate["t05"], plate["t06"], plate["t09"]
    assert t02["result"] == "PASS" and (t02["channels_ok"], t02["channels"]) == (8, 8) and t02["i8_at_0x69"]
    assert t05["result"] == "PASS"
    assert (t05["knocks"], t05["saturated_knocks"], t05["worst_peak_g"], t05["worst_sensor"]) == (9, 0, 15.2, "I7")
    assert (t05["saturation_limit_g"], t05["reinitialised"], t05["i2c_errors"]) == (15.5, 0, 0)
    assert t05["worst_peak_g"] < t05["saturation_limit_g"]
    assert t06["result"] == "PASS"
    assert (t06["median_mg"], t06["noisiest"], t06["noisiest_mg"], t06["threshold_mg"]) == (4.56, "I2", 4.99, 22.8)
    # no RESULT line: the log ends after the fourth knock; every idle check passes
    assert t09["result"] is None and (t09["idle_checks_passed"], t09["idle_checks"]) == (8, 8)
    assert t09["idle_counts"] == [1909.2, 1909.2, 1800.5, 1893.4]
    assert t09["idle_rms"] == [2.63, 2.53, 2.22, 2.5]
    assert (t09["knocks"], t09["knocks_at_adc_rail"], t09["channels_at_adc_rail"]) == (4, 4, ["A0", "A1", "A3"])
    assert t09["spikes_per_second"] == [232, 221, 0, 227] and max(t09["spike_largest_counts"]) == 90
    # spikes above the trigger level, and still no trigger before the first knock
    assert max(t09["spike_largest_counts"]) > t09["trigger_counts"] == 60
    assert t09["armed_before_first_knock_s"] == pytest.approx(11.09, abs=0.01)
    c = results["calc"]["plate"]
    assert c["trigger_over_noisiest"] == pytest.approx(60.1, abs=0.05)
    assert c["trigger_over_median_noise"] == pytest.approx(65.8, abs=0.05)
    assert c["a2_idle_drop_counts"] == pytest.approx(93.8)
    # logs from before 10 December have no spike count
    assert results["logs"]["t09"]["spikes_per_second"] == []
    assert results["status"]["spikes"] == {**results["status"]["spikes"], "false_knocks": 94, "false_knock_seconds": 64, "trigger_samples": 3}


def test_evaluation_of_benchmark_1(results):
    ev, c, d = results["eval"], results["calc"]["eval"], results["display"]
    assert (ev["knocks"], ev["correct"], ev["uncertain"], ev["wrong"]) == (90, 84, 4, 2)
    assert (ev["per_zone"], ev["order"], ev["skipped"], ev["redone"], ev["watchdog_restarts"]) == (10, "shuffled", 0, 0, 0)
    assert ev["settings"] == {"thr_mg": 300.0, "ratio": 1.05, "gains": [1.089, 1.078, 1.125, 0.98, 0.954, 0.996, 0.878, 0.955, 1.212]}
    assert all(sum(row) + unsure == ev["per_zone"] for row, unsure in zip(ev["confusion"], ev["uncertain_by_zone"]))
    assert c["zone_right"] == [9, 10, 10, 9, 7, 10, 10, 9, 10] and c["weakest_zone"] == 4
    assert c["accuracy"] == pytest.approx(84 / 90) and c["accuracy_answered"] == pytest.approx(84 / 86)
    # the error as the file states it, recomputed from the cell centres
    assert c["mean_error_cm"] == pytest.approx(ev["mean_error_cm_stated"]) == pytest.approx(20 / 86)
    # Wilson interval for 84 of 90
    low, high = c["interval95"]
    assert (round(100 * low, 1), round(100 * high, 1)) == (86.2, 96.9)
    assert low < results["design"]["accuracy_criterion_pct"] / 100 < high
    # the firmware's rule, applied here to the recorded values, gives the recorded answers
    assert c["replay_by_ratio"]["1.05"] == {"correct": 84, "uncertain": 4, "wrong": 2}
    assert c["replay_by_ratio"]["1.20"]["uncertain"] == 16 and c["replay_by_ratio"]["1.30"]["uncertain"] == 32
    assert c["replay_board_now"] == {"correct": 86, "uncertain": 3, "wrong": 1}
    assert c["second_over_largest"]["median"] == pytest.approx(0.733, abs=0.001)
    assert (d["b1.pct"], d["b1.pct_answered"], d["b1.ci_lo"], d["b1.ci_hi"]) == ("93.3", "97.7", "86", "97")


def test_the_rule_and_the_interval():
    assert bn.decide([1.0, 2.0, 2.2], 1.05) == 2 and bn.decide([1.0, 2.0, 2.05], 1.05) is None
    low, high = bn.wilson(5, 10)
    assert low == pytest.approx(1 - high) and 0.23 < low < 0.24


def test_evaluation_file_holds_no_path(monkeypatch, tmp_path):
    text = bn.EVAL.read_text(encoding="utf-8")
    assert "/home/" not in text and "\\\\" not in text
    data = json.loads(text)
    assert data["log"] == "2026-12-16_152935_eval.log" and data["labels"] == "2026-12-16_152935_eval.labels"
    # a copy with a path in it is refused
    data["log"] = "/somewhere/" + data["log"]
    changed = tmp_path / "eval.json"
    changed.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(bn, "EVAL", changed)
    monkeypatch.setattr(bn, "REPO", tmp_path)
    with pytest.raises(bn.SourceError, match="holds a path"):
        bn.parse_eval()


def test_values_typed_by_hand(results):
    manual, c = results["manual"], results["calc"]
    t07, now, study = manual["t07"], manual["board_now"], manual["feature_study"]
    for entry in (t07, manual["live"], now, study):
        assert entry["source"]
    # the solver scales the gains to a mean of 1
    assert sum(t07["gains_solver"]) / 9 == pytest.approx(1.0, abs=0.001)
    assert t07["gains_solver"].index(min(t07["gains_solver"])) == 3
    limit = results["design"]["t7_spread_limit_pct"]
    assert limit == 10
    assert c["t07"]["i0_i4_off_pct"] < limit < c["t07"]["i2_i6_off_pct"] and t07["centre_after_calibration"]["corner_spread_pct"] > limit
    assert t07["result"] == "FAIL" and results["tests"]["T7"]["state"] == "fail"
    # what is on the board: the evaluated settings but for I4; the solver's gains but for I3 and I4
    assert (now["thr_mg"], now["ratio"]) == (results["eval"]["settings"]["thr_mg"], results["eval"]["settings"]["ratio"])
    assert c["eval"]["gains_changed_since"] == ["I4"] and c["eval"]["gains_set_by_hand"] == ["I3", "I4"]
    rows = results["tables"]["gains"]["rows"]
    assert [sum(row["changed"]) for row in rows] == [0, 1, 1]
    # the study of the T7 windows
    # ten recordings in use: the earlier of the two I5 recordings is discarded
    assert (t07["files"], t07["files_used"], study["files"]) == (11, 10, 10)
    assert study["knocks"] == study["files"] * t07["knocks_per_file"] == c["t07"]["knocks"] == 200
    assert study["correct"] == {"peak_whole_window": 158, "energy_whole_window": 179, "energy_first_4_samples": 196}
    assert study["own_sensor_peak_within_3_samples"] == 188 and study["correct_one_sample_late"] == 126
    guard = study["energy_guard"]
    assert guard["correct"] + guard["uncertain"] + guard["wrong"] == study["knocks"]
    d = results["display"]
    assert (d["fs.peak_pct"], d["fs.energy_pct"], d["fs.early_pct"], d["fs.late_pct"]) == ("79.0", "89.5", "98.0", "63.0")
    assert (c["study"]["early_window_ms"], c["study"]["peak_within_ms"]) == (10.0, 5.0)
    assert len(study["cautions"]) == 4


def test_slides_say_what_is_measured_and_what_is_not():
    html = (DECK / "index.html").read_text(encoding="utf-8")
    sections = re.findall(r'<section (?:class="[^"]*" )?id="([\w-]+)">(.*?)</section>', html, re.S)
    by_id = dict(sections)
    # every main content slide says what is measured, computed or not run
    for sid in ("goal", "plate", "system", "bus", "frontend", "piezo-path", "accel-path", "programs", "results", "faults",
                "benchmark1", "early", "classifier", "t10", "collect", "finding", "fix", "b2-methods", "b2-results"):
        assert 'class="status-line' in by_id[sid], sid
    assert "Cause not measured." in by_id["fix"]
    assert "No clear advantage." in by_id["early"]
    # every slide but the title and the backup divider has speaker notes
    for sid, body in sections:
        if sid not in ("backup",):
            assert '<aside class="notes">' in body, sid
    # no author name in the page: they come from the authors file
    assert "AUTHOR 1" in by_id["title"]
    # no number of the new slides is typed into the page
    for typed in ("93.3", "96.7", "84.4", "77.8", "72.2", "334", "8.26", "10.24", "2048", "1199", "1 199", "22.5", "1807"):
        assert typed not in html, typed


# ---- the final deck --------------------------------------------------------------


def test_piezo_path_arithmetic(results):
    p, a, d = results["final"]["piezo"], results["acquisition"], results["display"]
    assert (a["sysclk_hz"], a["adc_prescaler"], a["sample_time_cycles"], a["conversion_cycles"]) == (80_000_000, 8, 12.5, 25)
    assert p["adc_clock_mhz"] == 10 and p["conversion_us"] == 2.5 and p["sample_time_us"] == 1.25
    assert p["conversions_per_s"] == 400_000 and p["rate_per_channel"] == 100_000
    assert (p["ring_frames"], p["half_frames"]) == (2048, 1024)
    assert p["half_ms"] == pytest.approx(10.24) and p["ring_ms"] == pytest.approx(20.48)
    assert a["trigger_counts"] == 60 and a["trigger_samples"] == 3
    assert p["trigger_mv"] == pytest.approx(60 * 3300 / 4096) and d["pz.trig_mv"] == "48"
    assert (d["pz.conv_per_s"].replace("\xa0", " "), d["pz.half_ms"]) == ("400 000", "10.24")


def test_accelerometer_path_arithmetic(results):
    b, d = results["final"]["bus"], results["display"]
    assert b["byte_us"] == pytest.approx(22.5)
    # nine sensors at 400 Hz while one sensor waits nine halves of 10.24 ms
    assert b["visit_frames"] == pytest.approx(400 * 9 * 0.01024) and b["visit_frames_rounded"] == 37
    assert b["visit_bytes"] == 37 * 6 + 10 == 232
    assert b["visit_nominal_ms"] == pytest.approx(232 * 22.5e-3)
    assert (d["ac.visit_nominal_ms"], d["ac.visit_real_ms"], d["ac.cap_bytes"]) == ("5.2", "6.4", "298")
    assert b["visit_measured_ms"] == pytest.approx(8.26)
    assert (d["ac.fifo_frames"], d["ac.fifo_ms"], d["ac.header_frames"], d["ac.header_ms"]) == ("170", "425", "143", "357")


def test_the_idle_recording(results):
    i, d = results["final"]["idle"], results["display"]
    assert i["knocks"] == 17 and i["by_source"] == {"P2": 15, "P3": 2}
    assert i["burst_only"] == 15 and i["burst_only_sources"] == ["P2"] and i["slow"] == [42, 44]
    assert len(i["series"]) == 1100 and all(len(row) == 4 for row in i["series"])
    # the burst: about the length of one FIFO read of the status line
    assert i["burst_ms"] == pytest.approx(results["final"]["bus"]["visit_measured_ms"], abs=0.3)
    # quiet before and after, large inside
    assert max(i["quiet_pre_max"]) <= 10 and max(i["quiet_rms"]) < 4
    assert min(i["burst_max"]) > 90
    # P1 and P3: every large sample on one frame of three
    assert i["large_on_one_phase"][1] == i["large_samples"][1] > 100
    assert i["large_on_one_phase"][3] == i["large_samples"][3] > 100
    # the trigger frames on P2: three in a row beyond 60 counts on one side (from the median rest)
    assert i["source"] == "P2" and all(v < -50 for v in i["trigger_frames"])
    assert (i["proc_us"], i["copy_us"]) == (3971, 1199)
    assert (d["idle.accepted"], d["idle.ignored"]) == ("15", "2")


def test_the_idle_excerpt_holds_no_path():
    for name in ("idle-20261218.log", "idle-20261218-knocks.csv", "t10-20261218.csv"):
        text = (DECK / "data" / "excerpts" / name).read_text(encoding="utf-8")
        assert "/home/" not in text and "\\" not in text and "@" not in text, name


def test_t10_on_the_plate(results):
    t, d = results["final"]["t10"], results["display"]
    assert len(t["knocks"]) == 10 and t["first_two_as_expected"] == 10 and t["nearest_two"] == [2, 3]
    assert t["distances_cm"] == pytest.approx([22.847, 21.024, 5.099, 10.296], abs=0.001)
    assert (d["t10.v_min"], d["t10.v_max"], d["t10.v_med"]) == ("278", "380", "334")
    assert (d["t10.res_min"], d["t10.res_max"]) == ("24", "99")
    # each line's speed is the inverse of its slope (µs per cm → m/s)
    for k in t["knocks"]:
        assert k["v_m_s"] == pytest.approx(1e4 / k["slope_us_per_cm"])


def test_benchmark1_runs(results):
    runs = {r["key"]: r for r in results["final"]["b1_runs"]}
    assert len(runs) == 7 and all(r["knocks"] == 90 for r in runs.values())
    assert (runs["dec17_peak"]["correct"], runs["dec17_peak"]["uncertain"], runs["dec17_peak"]["wrong"]) == (77, 3, 10)
    assert (runs["dec17_early"]["correct"], runs["dec17_early"]["uncertain"], runs["dec17_early"]["wrong"]) == (78, 8, 4)
    d = results["display"]
    assert [d[f"run.{k}.pct"] for k in ("dec18_a_rule", "dec18_a_clf", "dec18_b_rule", "dec18_b_clf")] == ["84.4", "96.7", "77.8", "72.2"]
    # the classifier meets the target at the centres in that run, and nowhere else
    target = results["design"]["accuracy_criterion_pct"]
    assert [k for k, r in runs.items() if r["pct"] >= target] == ["dec18_a_clf"]
    for entry in results["manual_final"].values():
        if isinstance(entry, dict):
            assert entry["source"]


FIGURE_VALUES = {
    # figure: (display key, text the figure prints)
    "piezo-path": [("pz.conv_per_s", "400 000 conversions"), ("pz.ring_frames", "2048 frames"), ("pz.ring_ms", "20.48 ms"),
                   ("pz.conv_us", "2.5 µs per conversion"), ("pz.sample_us", "1.25 µs of it sampling"),
                   ("pz.frame_us", "10 µs"), ("pz.trig_counts", "60 counts"), ("pz.half_frames", "frames 0 … 1023")],
    "accel-path": [("ac.fifo_bytes", "1024 bytes"), ("ac.fifo_frames", "170 frames"), ("ac.fifo_ms", "425 ms"),
                   ("ac.byte_us", "22.5 µs"), ("ac.visit_bytes", "232 bytes"), ("ac.visit_nominal_ms", "5.2 ms"),
                   ("ac.visit_frames", "37 frames"), ("ac.addressing", "10 + 6n")],
    "acq-timeline": [("ac.visit_real_ms", "6.4 ms"), ("kc.ready_s", None)],
}


def test_figures_print_the_values_of_the_sources(results):
    d = results["display"]
    for name, pairs in FIGURE_VALUES.items():
        tex = (bn.REPO / "figures" / f"{name}.tex").read_text(encoding="utf-8")
        for key, text in pairs:
            if text is None:
                continue
            value = d[key].replace("\xa0", " ")
            if key == "pz.half_frames":
                value = str(int(value) - 1)
            assert value in text, (name, key, value, text)
            assert text in tex, (name, text)
    # the timeline draws the after-knock steps at the times of collect.md
    tl = (bn.REPO / "figures" / "acq-timeline.tex").read_text(encoding="utf-8")
    a = results["acquisition"]
    assert f"(\\xa+{100 + a['imu_wait_ms']}*\\s,1.96)" in tl
    assert "rectangle ++(6.4*\\s,0.38)" in tl and d["ac.visit_real_ms"] == "6.4"
    assert "\\def\\t{10.24*\\k}" not in tl and "10.24*\\k" in tl


# ---- Benchmark 2 drop-in ---------------------------------------------------------

import import_b2  # noqa: E402


def _evaluate_output(synthetic: bool) -> dict:
    metrics = {"knocks": 10, "estimated": 9, "no_estimate": 1, "no_estimate_share": 0.1, "mean_cm": 2.0, "median_cm": 1.5,
               "p90_cm": 3.0, "zone_accuracy": 0.9, "zone_accuracy_all": 0.8}
    method = {"folds": [{"fold": "fold 0", "v_eff_m_s": 330.0}], "failures": [], "metrics": metrics, "per_point": [
        {"x_cm": -12.0, "y_cm": 8.0, "knocks": 5, "no_estimate": 0, "mean_cm": 2.0, "median_cm": 1.5, "bias_x_cm": 0.1, "bias_y_cm": 0.1},
        {"x_cm": 0.0, "y_cm": 8.0, "knocks": 5, "no_estimate": 5, "mean_cm": None, "median_cm": None, "bias_x_cm": None, "bias_y_cm": None}]}
    return {
        "format_version": 1, "synthetic": synthetic, "notice": "SYNTHETIC DATA" if synthetic else "", "knocks": 10,
        "sessions": [{"name": "20261219-101010_main", "set": "main", "person": "A", "tool": "fingertip", "force": "medium", "knocks": 10, "synthetic": synthetic}],
        "config": {"methods": ["floor", "b1", "2c"], "folds": 5, "seed": 0, "features": {}},
        "notes": [], "feature_summary": {}, "quantization_floor_cm": 3.2,
        "splits": {"leave-points-out": {"folds": 5, "test_knocks": 10,
                                        "methods": {"floor": method, "b1": method, "2c": method}}},
        "skipped": {},
    }


def test_import_refuses_synthetic_results():
    with pytest.raises(import_b2.ImportError_, match="synthetic"):
        import_b2.reduce_evaluate(_evaluate_output(True))
    unmarked = _evaluate_output(False)
    del unmarked["synthetic"]
    with pytest.raises(import_b2.ImportError_):
        import_b2.reduce_evaluate(unmarked)


def test_a_changed_flag_does_not_make_synthetic_results_real(tmp_path):
    # what happened once: the flag at the top of a synthetic run was set to
    # false by hand to try the layout, and the importer took it
    relabelled = {**_evaluate_output(True), "synthetic": False, "notice": ""}
    with pytest.raises(import_b2.ImportError_, match="session in it is synthetic"):
        import_b2.reduce_evaluate(relabelled)
    unmarked = _evaluate_output(False)
    del unmarked["sessions"][0]["synthetic"]
    with pytest.raises(import_b2.ImportError_, match="not marked"):
        import_b2.reduce_evaluate(unmarked)
    # sessions recorded from the simulator carry no synthetic flag of their own
    simulated = _evaluate_output(False)
    simulated["sessions"][0]["person"] = "sim"
    with pytest.raises(import_b2.ImportError_, match="simulator"):
        import_b2.reduce_evaluate(simulated)
    # the text beside the numbers still tells
    (tmp_path / "results.json").write_text(json.dumps(_evaluate_output(False)), encoding="utf-8")
    with pytest.raises(import_b2.ImportError_, match="missing"):
        import_b2.import_evaluate(tmp_path)
    (tmp_path / "results.md").write_text("**SYNTHETIC DATA: generated**", encoding="utf-8")
    with pytest.raises(import_b2.ImportError_, match="SYNTHETIC DATA"):
        import_b2.import_evaluate(tmp_path)


def test_live_eval_refuses_a_model_trained_on_synthetic_sessions():
    live = {"kind": "knock-locate-live-eval", "synthetic": False, "notice": "", "score": {},
            "model": {"method": "2c", "sessions": ["20261219-101010_main"], "synthetic": True}}
    with pytest.raises(import_b2.ImportError_, match="model was trained"):
        import_b2.reduce_live_eval(live)
    live["model"]["synthetic"] = False
    assert "20261219" not in json.dumps(import_b2.reduce_live_eval(live))
    # a recorded training session, replayed through the model it trained
    with pytest.raises(import_b2.ImportError_, match="very knocks"):
        import_b2.reduce_live_eval({**live, "session": "20261219-101010_main"})
    assert import_b2.reduce_live_eval({**live, "session": "20261223-200000_live-eval"})["method"] == "2c"


def test_import_keeps_the_points_of_the_best_method_only():
    data = _evaluate_output(False)
    methods = data["splits"]["leave-points-out"]["methods"]
    methods["2a"] = json.loads(json.dumps(methods["2c"]))
    methods["2a"]["metrics"]["median_cm"] = 1.2
    methods["2a"]["per_point"][0]["median_cm"] = 1.1
    methods["floor"] = {**methods["floor"], "metrics": {**methods["floor"]["metrics"], "median_cm": 0.5}}   # a reference is never the best
    out = import_b2.reduce_evaluate(data)
    assert out["error_map"] == {"method": "2a", "points": [
        {"x_cm": -12.0, "y_cm": 8.0, "knocks": 5, "no_estimate": 0, "median_cm": 1.1},
        {"x_cm": 0.0, "y_cm": 8.0, "knocks": 5, "no_estimate": 5, "median_cm": None}]}
    data["splits"] = {"random": data["splits"]["leave-points-out"]}
    with pytest.raises(import_b2.ImportError_, match="no leave-points-out split"):
        import_b2.reduce_evaluate(data)


def test_the_slide_counts_sessions_and_people_and_names_the_missing_splits():
    one = {"knocks": 10, "sessions": [{}], "persons": ["A"]}
    assert bn.b2_data_text(one) == "10 knocks, 1 session, 1 person (A)"
    assert bn.b2_data_text({**one, "sessions": [{}] * 3, "persons": ["A", "B"]}) == "10 knocks, 3 sessions, 2 people (A, B)"
    skipped = {"leave-person-out": "fewer than two people in the main set", "robust": "no set besides 'main' (or no main set)"}
    assert bn.b2_skipped_text(skipped) == ("Not formed: unseen person (fewer than two people in the main set); "
                                           "another set (no set besides 'main').")
    assert bn.b2_skipped_text({}) == "Every split was formed."
    splits = {"random": {"methods": {"2a": {"no_estimate_share": 0.0}}}, "robust:later": {"methods": {"2c": {"no_estimate_share": 0.021}}}}
    assert bn.b2_none_text(splits) == "Without an estimate: at most 2.1 % of the knocks (2c, later)."
    assert bn.b2_none_text({"random": splits["random"]}) == "Every knock got an estimate."


def test_import_drops_session_names_and_tables():
    out = import_b2.reduce_evaluate(_evaluate_output(False))
    text = json.dumps(out)
    assert "20261219-101010_main" not in text and "per_point" not in text
    assert out["imported_by"] == "slides/final/tools/import_b2.py" and out["synthetic"] is False
    assert out["sessions"] == [{"set": "main", "person": "A", "tool": "fingertip", "force": "medium", "knocks": 10}]
    assert out["splits"]["leave-points-out"]["methods"]["2c"]["v_eff_m_s"] == [330.0]


def test_the_deck_builds_with_imported_results(monkeypatch, tmp_path):
    folder = tmp_path / "b2"
    folder.mkdir()
    (folder / "evaluate.json").write_text(json.dumps(import_b2.reduce_evaluate(_evaluate_output(False))), encoding="utf-8")
    monkeypatch.setattr(bn, "B2_DIR", folder)
    built = bn.build()
    d = built["display"]
    assert built["b2_view"]["best_leave_points_out"] == "2c"
    assert (d["b2r.best"], d["b2r.best_median"], d["b2r.knocks"], d["b2r.data"]) == ("2c", "1.50", "10", "10 knocks, 1 session, 1 person (A)")
    html = (DECK / "index.html").read_text(encoding="utf-8")
    keys = set(re.findall(r"\{\{\s*(b2r\.[\w.]+)\s*\}\}", html))
    assert keys and keys <= set(d)
    # a synthetic file in data/b2/ is refused by the builder too
    (folder / "evaluate.json").write_text(json.dumps({**_evaluate_output(True), "imported_by": "slides/final/tools/import_b2.py"}), encoding="utf-8")
    with pytest.raises(bn.SourceError, match="synthetic"):
        bn.build()


def test_the_deck_shows_the_imported_numbers(results):
    # the import of 24 December 2026; update after a new one
    ev, live = (json.loads((DECK / "data" / "b2" / name).read_text(encoding="utf-8")) for name in ("evaluate.json", "live_eval.json"))
    assert results["b2"] == {"evaluate": ev, "live_eval": live}
    d, splits, score = results["display"], ev["splits"], live["score"]
    assert (ev["knocks"], d["b2r.best"], len(ev["error_map"]["points"])) == (1705, "2d-gp", 71)
    for key, split in (("known", "random"), ("best", "leave-points-out"), ("person", "leave-person-out"), ("later", "robust:later")):
        assert d[f"b2r.{key}_median"] == f"{splits[split]['methods']['2d-gp']['median_cm']:.2f}"
    assert [d[f"b2r.{k}_median"] for k in ("known", "best", "person", "later", "floor")] == ["1.03", "2.64", "1.86", "1.32", "2.83"]
    assert (d["b2l.median"], d["b2l.mean"], d["b2l.p90"], d["b2l.max"]) == ("1.32", "1.73", "3.60", "4.82")
    assert (d["b2l.knocks"], d["b2l.estimated"], d["b2l.positions"], d["b2l.near"]) == ("60", "60", "30", "2")
    # the score is that of the knocks the map is drawn from
    errors = [t["error_cm"] for t in live["trials"]]
    assert len(errors) == score["knocks"] and median(errors) == pytest.approx(score["median_cm"], abs=1e-3)
    assert sum(e <= 2 for e in errors) / len(errors) == pytest.approx(score["within_target_share"])
    for t in live["trials"]:
        assert set(t) == set(import_b2.TRIAL_KEYS)
        assert t["error_cm"] == pytest.approx(math.hypot(t["est_x_cm"] - t["x_cm"], t["est_y_cm"] - t["y_cm"]), abs=2e-3)
    # the target is met live and missed in the strict test: both, wherever one is
    assert score["median_cm"] < results["design"]["b2_target_cm"] < splits["leave-points-out"]["methods"]["2d-gp"]["median_cm"]
    html = (DECK / "index.html").read_text(encoding="utf-8")
    for sid in ("goal", "b2-results", "demo", "conclusions"):
        shown = html.split(f'id="{sid}">')[1].split("<aside")[0]
        assert "{{b2l.median}}" in shown and "{{b2r.best_median}}" in shown, sid
    for typed in ("1.32", "2.64", "1.03", "1.86", "2.83", "1.73", "4.82", "68.3", "458", "4.04", "3.87", "2.59", "1.28", "1449", "1705", "1530"):
        assert typed not in html, typed


def test_benchmark2_page_has_the_table_of_the_import(results):
    page = bn.B2_DOC.read_text(encoding="utf-8")
    splits = results["b2"]["evaluate"]["splits"]
    for name in splits["random"]["methods"]:
        cells = " | ".join(f"{e['methods'][name]['median_cm']:.2f} ({e['methods'][name]['p90_cm']:.1f})" for e in splits.values())
        assert f"| `{name}` | {cells} |" in page, name


def test_a_live_position_that_was_trained_on_is_not_new():
    live = {"trials": [{"x_cm": 0.0, "y_cm": 2.0}, {"x_cm": 0.0, "y_cm": 2.0}, {"x_cm": 4.0, "y_cm": 0.0}]}
    at = bn.live_positions(live, [{"x_cm": 0.0, "y_cm": 0.0}, {"x_cm": 4.0, "y_cm": 0.0}])
    assert at == {"positions": 2, "trained_on": 1, "nearest_min_cm": 0.0, "nearest_max_cm": 2.0}


def test_the_fault_of_i5(results):
    i5, d = results["manual_final"]["i5_fault"], results["display"]
    assert (d["i5.good"], d["i5.good_knocks"].replace("\xa0", " "), d["i5.bad"], d["i5.without"]) == ("17:42", "1 449", "17:50", "1.28")
    html = (DECK / "index.html").read_text(encoding="utf-8")
    # how far the repair is stands in one place and is printed on both slides
    assert i5["repair_status"] not in html
    for sid in ("faults", "i5-fault"):
        shown = html.split(f'id="{sid}">')[1].split("<aside")[0]
        assert "{{i5.repair}}" in shown and "not proven" in shown.lower(), sid


def test_knock_collect_before_and_after_the_fix(results):
    fixed, hand, d = results["collect_status"], results["manual_final"]["after_fix"], results["display"]
    assert fixed["proc_us_before"] == 4000 and fixed["proc_us"] == [1120, 1124]
    assert fixed["readout_us"] == [271056, 271444] and d["fix.readout_ms"] == "271"
    assert (fixed["frames"], fixed["frames_expected"], fixed["frames_ms"]) == (143, 146, 357)
    assert fixed["frames"] == results["acquisition"]["header_frames"]
    assert fixed["rise"] == {"knocks": 18, "samples": [1, 2], "windows": 148, "of": 162}
    assert fixed["rise"]["of"] == 9 * fixed["rise"]["knocks"]
    assert hand["unread_us_max"] < hand["unread_us_limit"] == pytest.approx(1e3 * results["final"]["piezo"]["ring_ms"])
    assert fixed["loose_wire"] == {"knocks": 32, "rest": [1802, 1813], "after": [1897, 1915], "t09_rest": 1800.5}
    html = (DECK / "index.html").read_text(encoding="utf-8")
    fix = html.split('<section id="fix">')[1].split("</section>")[0]
    assert "todo-slot" not in fix and "Source unknown" in fix


def test_the_bus_and_piezo_budget_of_the_present_firmware(results):
    d, kt = results["display"], results["manual_final"]["knock_timing"]
    assert (d["now.live_bytes"], d["now.live_nominal_ms"], d["t04.loop_avg_ms"]) == ("58", "11.7", "14.4")
    assert (d["now.sensor_kb"], d["now.sensor_ms"]) == ("1.1", "30")
    need = (5 * 2.5 + 50 + 271.444 * 8 / 9) * 2500 / kt["period_min_us"]
    assert d["now.need_ms"] == f"{need:.0f}" == "308" and need < 357
    assert (d["now.busy_ms"], d["now.busy_pct"]) == ("4.0", "39")
    assert (d["now.read_done_ms"], d["now.sent_s"], d["now.ready_s"]) == ("321", "0.72", "0.81")
    page = (DECK.parents[1] / "docs/app/collect.md").read_text(encoding="utf-8")
    assert "about 0.81 s |" in page and "33 kB in 396 ms" in page


def test_settings_of_the_learned_methods(results):
    d, splits = results["display"], results["b2"]["evaluate"]["splits"]
    assert d["ml.features"] == "21" and d["ml.params"].replace("\xa0", " ") == "1 266"
    assert d["ml.k"] == d["ml.k_grid"].split(", ")[-1] == "27" and d["ml.k_n"] == "4 of 5"
    unseen = splits["leave-points-out"]["methods"]
    assert d["b2r.knn_unseen"] == f"{unseen['2d-knn']['median_cm']:.2f}"
    assert d["b2r.mlp_unseen"] == f"{unseen['2d-mlp']['median_cm']:.2f}"
