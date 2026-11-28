"""AI4I 2020 realism analysis (level B): read-only loader, statistics, comparison and command line.

Small synthetic CSV files cover validation and edge cases; tests on the real dataset skip when it is absent. Every
test checks that inputs are never modified. Nothing here touches the application, its data sources or the frozen M8
evaluation set."""

import hashlib
import json
from pathlib import Path

import pytest

from evaluation.ai4i import analysis as an
from evaluation.ai4i.loader import DOCUMENTED_SHA256, EXPECTED_HEADER, Ai4iError, load_ai4i

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "data" / "external" / "ai4i2020" / "ai4i2020.csv"
REAL_TOOLKIT = ROOT / "data" / "plantguard" / "mock_api"
HEADER = ",".join(EXPECTED_HEADER)
ROWS = [
    "1,M14860,M,298.1,308.6,1551,42.8,0,0,0,0,0,0,0",
    "2,L47181,L,298.2,308.7,1408,46.3,3,0,0,0,0,0,0",
    "3,L47182,L,298.1,308.5,1498,49.4,5,1,0,1,0,0,0",
    "4,H29424,H,298.2,308.6,1433,39.5,7,1,0,0,0,0,0",
    "5,L47184,L,298.2,308.7,1408,40.0,9,0,0,0,0,0,1",
]
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()  # noqa: E731
real_only = pytest.mark.skipif(not REAL.is_file(), reason="AI4I dataset not present")


def write(tmp_path, lines, name="ai4i.csv"):
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def toolkit(tmp_path):
    folder = tmp_path / "mock_api"
    folder.mkdir()
    (folder / "telemetry.csv").write_text(
        "asset_tag,hour_index,vibration_mm_s,temp_c,current_a,seeded_fault\n"
        "A-01,0,2.0,50.0,10.0,False\nA-01,1,3.0,52.0,,True\nB-01,0,-999,55.0,12.0,False\nB-01,1,4.0,abc,11.0,False\n",
        encoding="utf-8")
    (folder / "telemetry_pressure.csv").write_text("asset_tag,hour_index,pressure_bar\nA-01,0,200.0\nA-01,1,190.0\n",
                                                  encoding="utf-8")
    (folder / "asset_classes.csv").write_text(
        "asset_code,vibration_warning_mm_s,vibration_trip_mm_s,temp_warning_c,temp_trip_c,pressure_low_alarm_bar\n"
        "A,4.5,7.1,72,86,185.0\nB,5.6,8.5,78,92,\n", encoding="utf-8")
    return folder


# ---------------------------------------------------------------- loading and validation


def test_a_valid_file_loads_typed_rows_and_is_not_modified(tmp_path):
    path = write(tmp_path, [HEADER, *ROWS])
    before = sha(path)
    ds = load_ai4i(path)
    assert sha(path) == before
    assert ds.total_rows == 5 and len(ds.rows) == 5 and ds.rejected_rows == 0
    first = ds.rows[0]
    assert first["UDI"] == 1 and first["Type"] == "M" and first["Air temperature [K]"] == 298.1
    assert isinstance(first["Rotational speed [rpm]"], int) and first["Machine failure"] == 0
    assert sum(ds.missing.values()) == 0 and sum(ds.invalid.values()) == 0


@pytest.mark.parametrize("header, message", [
    (HEADER.replace(",RNF", ""), "missing"),
    (HEADER + ",Extra", "unexpected"),
    (",".join(reversed(EXPECTED_HEADER)), "order"),
])
def test_a_wrong_header_is_refused(tmp_path, header, message):
    with pytest.raises(Ai4iError, match=message):
        load_ai4i(write(tmp_path, [header, *ROWS]))


def test_missing_and_invalid_values_are_reported_not_repaired(tmp_path):
    bad = [ROWS[0], "2,L47181,L,,308.7,1408,46.3,3,0,0,0,0,0,0", "3,X47182,Q,298.1,308.5,fast,49.4,5,2,0,1,0,0,0", ROWS[3]]
    path = write(tmp_path, [HEADER, *bad])
    before = sha(path)
    ds = load_ai4i(path)
    assert sha(path) == before
    assert ds.total_rows == 4 and len(ds.rows) == 2 and ds.rejected_rows == 2
    assert ds.missing["Air temperature [K]"] == 1
    assert ds.invalid["Product ID"] == 1 and ds.invalid["Type"] == 1 and ds.invalid["Rotational speed [rpm]"] == 1
    assert ds.invalid["Machine failure"] == 1 and ds.invalid_examples["Type"] == [3]


def test_a_row_with_the_wrong_number_of_cells_is_rejected(tmp_path):
    ds = load_ai4i(write(tmp_path, [HEADER, ROWS[0], "2,L47181,L,298.2"]))
    assert len(ds.rows) == 1 and ds.invalid_examples["_row_length"] == [2]


@pytest.mark.parametrize("content", [None, "", HEADER + "\n"])
def test_missing_empty_or_row_less_files_are_refused(tmp_path, content):
    path = tmp_path / "ai4i.csv"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(Ai4iError):
        load_ai4i(path)


def test_non_utf8_input_is_refused(tmp_path):
    path = tmp_path / "ai4i.csv"
    path.write_bytes(b"\xff\xfe\x00broken")
    with pytest.raises(Ai4iError, match="UTF-8"):
        load_ai4i(path)


# ---------------------------------------------------------------- statistics and failure distribution


def test_describe_is_deterministic_and_correct():
    d = an.describe([4.0, 1.0, 3.0, 2.0])
    assert (d["count"], d["min"], d["max"], d["mean"], d["p50"]) == (4, 1.0, 4.0, 2.5, 2.0)
    assert d["std"] == round((1.25) ** 0.5, 4) and an.describe([]) == {"count": 0}


def test_failure_distribution_and_label_consistency(tmp_path):
    profile = an.ai4i_profile(load_ai4i(write(tmp_path, [HEADER, *ROWS])))
    labels = profile["labels"]
    assert labels["machine_failure"] == 2 and labels["machine_failure_rate"] == 0.4
    assert labels["modes"] == {"TWF": 0, "HDF": 1, "PWF": 0, "OSF": 0, "RNF": 1}
    assert labels["consistency"] == {"failure_without_mode": 1, "mode_without_failure": 1,
                                     "rows_with_several_modes": 0, "mode_flags_total": 2}
    assert labels["by_type"]["L"] == {"rows": 3, "machine_failures": 1, "failure_rate": 0.3333}
    assert profile["type_counts"] == {"L": 3, "M": 1, "H": 1}
    assert profile["variables"]["Torque [Nm]"]["unit"] == "Nm"


def test_toolkit_profile_counts_quality_and_never_mixes_units(tmp_path):
    folder = toolkit(tmp_path)
    before = {p.name: sha(p) for p in folder.iterdir()}
    t = an.toolkit_profile(folder, error_codes=[-999])
    assert {p.name: sha(p) for p in folder.iterdir()} == before
    assert t["telemetry_rows"] == 4 and t["assets"] == 2 and t["rows_per_asset"] == [2]
    assert t["data_quality"]["vibration_mm_s"] == {"missing": 0, "non_numeric": 0, "sensor_error_code": 1}
    assert t["data_quality"]["temp_c"]["non_numeric"] == 1 and t["data_quality"]["current_a"]["missing"] == 1
    assert t["variables"]["vibration_mm_s"]["count"] == 3 and t["variables"]["temp_c"]["unit"] == "°C"
    assert t["seeded_fault"] == {"fault_hours": 1, "fault_hour_share": 0.25, "assets_with_fault": 1, "asset_share": 0.5}
    assert t["alarm_limits"]["pressure_low_alarm_bar"] == {"classes": 1, "min": 185.0, "max": 185.0}


def test_the_comparison_marks_non_comparable_quantities_and_converts_nothing(tmp_path):
    report = an.build_report(load_ai4i(write(tmp_path, [HEADER, *ROWS])), an.toolkit_profile(toolkit(tmp_path), [-999]))
    rows = {r["aspect"]: r for r in report["comparison"]}
    assert rows["temperature"]["comparable"].startswith("no")
    assert rows["structure"]["comparable"] == "no"
    assert rows["rotational speed, torque, tool wear"]["toolkit"] == "not recorded"
    assert rows["vibration, current, pressure"]["ai4i"] == "not recorded"
    text = json.dumps(report)
    assert "celsius" not in text.lower() and "273.15" not in text  # no unit conversion anywhere
    assert "no unit conversion" in report["not_done"]


def test_the_report_is_reproducible_and_carries_no_absolute_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path, [HEADER, *ROWS])
    folder = toolkit(tmp_path)
    first = an.build_report(load_ai4i(path), an.toolkit_profile(folder, [-999]))
    second = an.build_report(load_ai4i(path), an.toolkit_profile(folder, [-999]))
    assert first == second and first["results_digest"] == second["results_digest"]
    assert first["dataset"]["path"] == "ai4i.csv" and ":\\" not in json.dumps(first) and ":/" not in first["dataset"]["path"]


# ---------------------------------------------------------------- command line


def test_the_command_line_writes_reports_once_and_refuses_a_non_empty_folder(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_ai4i_analysis", ROOT / "scripts" / "run_ai4i_analysis.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    path = write(tmp_path, [HEADER, *ROWS])
    folder = toolkit(tmp_path)
    out = tmp_path / "out"
    assert cli.main(["--ai4i", str(path), "--toolkit-dir", str(folder), "--out", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["report.md", "results.json"]
    assert cli.main(["--ai4i", str(path), "--toolkit-dir", str(folder), "--out", str(out)]) == 3
    assert cli.main(["--ai4i", str(tmp_path / "missing.csv"), "--toolkit-dir", str(folder), "--out", str(tmp_path / "o2")]) == 3


def test_nothing_in_the_application_imports_the_analysis():
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "evaluation.ai4i" not in text and "ai4i2020" not in text, path


# ---------------------------------------------------------------- the real dataset


@real_only
def test_the_real_dataset_matches_its_documentation_and_stays_unchanged():
    before = sha(REAL)
    ds = load_ai4i(REAL)
    assert sha(REAL) == before == ds.sha256 == DOCUMENTED_SHA256
    assert ds.total_rows == 10_000 and len(ds.rows) == 10_000
    assert sum(ds.missing.values()) == 0 and sum(ds.invalid.values()) == 0


@real_only
def test_the_real_failure_counts_match_the_documented_values():
    labels = an.ai4i_profile(load_ai4i(REAL))["labels"]
    assert labels["machine_failure"] == 339
    assert labels["modes"] == {"TWF": 46, "HDF": 115, "PWF": 95, "OSF": 98, "RNF": 19}
    assert labels["consistency"]["mode_flags_total"] == 373


@real_only
@pytest.mark.skipif(not REAL_TOOLKIT.is_dir(), reason="toolkit tables not present")
def test_the_real_analysis_is_reproducible_and_leaves_both_datasets_unchanged():
    toolkit_files = sorted(REAL_TOOLKIT.glob("*.csv"))
    before = [sha(REAL)] + [sha(p) for p in toolkit_files]
    reports = [an.build_report(load_ai4i(REAL), an.toolkit_profile(REAL_TOOLKIT, [-999])) for _ in range(2)]
    assert reports[0]["results_digest"] == reports[1]["results_digest"]
    assert [sha(REAL)] + [sha(p) for p in toolkit_files] == before
    assert reports[0]["toolkit"]["telemetry_rows"] == 20_160 and reports[0]["toolkit"]["pressure_rows"] == 8_640
