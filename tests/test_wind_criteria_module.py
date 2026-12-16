from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from aeckit.cli import main
from aeckit.runtime import ModuleEngine, StateStore, run_wizard
from wind_criteria import WindCriteriaModule, build_verification_map_url, parse_lat_lon

SRC_MODULES_DIR = Path(__file__).resolve().parents[1] / "src"


def _stub_geocoder(mapping: Dict[str, Tuple[float, float]]):
    def _lookup(address: str) -> Optional[Tuple[float, float]]:
        return mapping.get(address.strip().lower())

    return _lookup


def test_parse_lat_lon_and_verification_url():
    assert parse_lat_lon("21.33162, -157.87052") == (21.33162, -157.87052)
    assert parse_lat_lon("  47.6062 -122.3321 ") == (47.6062, -122.3321)
    assert parse_lat_lon("1234 Nuuanu Ave, Honolulu, HI") is None
    assert parse_lat_lon("95.0, -157.8") is None

    url = build_verification_map_url(21.33162, -157.87052, "Kalihi, HI")
    assert url.startswith("https://aeclib.github.io/wind-criteria-tools/?")
    assert "lat=21.331620" in url
    assert "lon=-157.870520" in url
    assert "q=Kalihi" in url


def test_oahu_address_auto_resolves_kzt_and_exposure_into_ssot(tmp_path):
    proj_dir = tmp_path / "companies" / "demo" / "oahu-house"
    proj_dir.mkdir(parents=True)
    proj_file = proj_dir / "project.json"
    proj_file.write_text(json.dumps({"id": "oahu-house", "name": "Oahu House", "stories": 2}), encoding="utf-8")

    geocoder = _stub_geocoder({"kalihi, honolulu, hi": (21.33162, -157.87052)})
    store = StateStore(company_id="demo", project_id="oahu-house", base_path=tmp_path / "companies")
    engine = ModuleEngine(WindCriteriaModule(geocoder=geocoder), store)

    # Exposure & topography stay gated until site_location resolves
    init_out = engine.init()
    assert init_out["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in init_out["blocking_questions"]] == ["location", "basic_wind_speed_mph"]
    assert [q["field"] for q in init_out["confirmable_defaults"]] == [
        "risk_category",
        "use_conservative_ke",
        "enclosure_classification",
    ]

    # Single round-trip completes without asking for exposure or k_zt manually
    done = engine.set(
        {
            "location": "Kalihi, Honolulu, HI",
            "basic_wind_speed_mph": 105.0,
            "risk_category": "II",
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
        },
        source="user_confirmed",
    )
    assert done["status"] == "COMPLETE"
    assert done["outputs"]["k_zt"] == pytest.approx(1.34, abs=1e-6)
    assert done["outputs"]["exposure_category"] == "B"
    assert done["outputs"]["k_d"] == 0.85
    assert done["outputs"]["k_e"] == 1.0
    assert done["outputs"]["latitude"] == pytest.approx(21.33162, abs=1e-5)
    assert done["outputs"]["longitude"] == pytest.approx(-157.87052, abs=1e-5)
    assert "wind-criteria-tools" in done["outputs"]["verification_map_url"]

    # Concise project.json SSoT (no _modules) + full provenance report under reports/
    saved = json.loads(proj_file.read_text(encoding="utf-8"))
    assert saved["stories"] == 2
    assert saved["wind_criteria"]["k_zt"] == pytest.approx(1.34, abs=1e-6)
    assert saved["wind_criteria"]["exposure_category"] == "B"
    assert "_modules" not in saved

    report_file = proj_dir / "reports" / "wind_criteria.json"
    assert report_file.exists()
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["fields"]["k_zt"]["source"] == "lookup_cached"
    assert report["fields"]["exposure_category"]["source"] == "lookup_cached"


def test_oahu_direct_lat_lon_and_upstream_location_edit(tmp_path):
    store = StateStore(state_file=tmp_path / "oahu_direct.json")
    # Failing geocoder proves direct 'lat, lon' skips external geocoding
    engine = ModuleEngine(WindCriteriaModule(geocoder=lambda _: None), store)

    # Kailua (K_zt=1.1, Exposure C)
    res1 = engine.set(
        {
            "location": "21.3972, -157.7394",
            "basic_wind_speed_mph": 105.0,
            "risk_category": "II",
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
        },
        source="user_confirmed",
    )
    assert res1["status"] == "COMPLETE"
    assert res1["outputs"]["k_zt"] == pytest.approx(1.1, abs=1e-6)
    assert res1["outputs"]["exposure_category"] == "C"

    # Change location to Haleiwa (K_zt=1.12, Exposure D) -> invalidates and re-resolves automatically
    res2 = engine.set({"location": "21.5928, -158.1034"}, source="user_input")
    assert res2["status"] == "COMPLETE"
    assert res2["outputs"]["k_zt"] == pytest.approx(1.12, abs=1e-6)
    assert res2["outputs"]["exposure_category"] == "D"


def test_unmapped_region_falls_back_to_manual_turbotax_branches(tmp_path):
    geocoder = _stub_geocoder({"denver, co": (39.7392, -104.9903)})
    store = StateStore(state_file=tmp_path / "denver.json")
    engine = ModuleEngine(WindCriteriaModule(geocoder=geocoder), store)

    # Step 1: Provide unmapped Denver location + wind speed -> unlocks exposure & topography
    step1 = engine.set(
        {
            "location": "Denver, CO",
            "basic_wind_speed_mph": 115.0,
            "risk_category": "II",
            "use_conservative_ke": False,
            "enclosure_classification": "partially_enclosed",
        }
    )
    assert step1["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in step1["blocking_questions"]] == ["exposure_category", "site_elevation_ft"]
    assert [q["field"] for q in step1["confirmable_defaults"]] == ["isolated_hill_or_escarpment"]

    # Step 2: Enable isolated hill -> unlocks k_zt
    step2 = engine.set(
        {
            "exposure_category": "C",
            "site_elevation_ft": 5000.0,
            "isolated_hill_or_escarpment": True,
        }
    )
    assert step2["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in step2["blocking_questions"]] == ["k_zt"]

    # Manual k_zt < 1.0 must still be rejected for unmapped regions
    with pytest.raises(ValueError):
        engine.set({"k_zt": 0.9})

    done = engine.set({"k_zt": 1.25})
    assert done["status"] == "COMPLETE"
    assert done["outputs"]["k_zt"] == 1.25
    assert done["outputs"]["k_e"] == pytest.approx(0.8344, abs=1e-4)
    assert done["outputs"]["gc_pi_pos"] == 0.55
    assert done["outputs"]["gc_pi_neg"] == -0.55

    # Toggle back to conservative K_e
    updated = engine.set({"use_conservative_ke": True}, source="user_confirmed")
    assert updated["status"] == "COMPLETE"
    assert updated["outputs"]["k_e"] == 1.0


def test_human_wizard_oahu_auto_lookup(tmp_path):
    state_file = tmp_path / "wizard_oahu.json"
    store = StateStore(state_file=state_file)
    engine = ModuleEngine(WindCriteriaModule(geocoder=lambda _: None), store)

    # On Oahu: only location, wind speed, 'Y' to accept defaults, and 'Y' at Final Review — exposure & k_zt auto-resolve!
    answers = iter(["21.33162, -157.87052", "105", "Y", "Y"])
    transcript: List[str] = []

    final = run_wizard(engine, input_fn=lambda _: next(answers), output_fn=transcript.append)
    assert final["status"] == "COMPLETE"
    assert final["outputs"]["k_zt"] == pytest.approx(1.34, abs=1e-6)
    assert final["outputs"]["exposure_category"] == "B"


def test_wind_criteria_cli_end_to_end(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("AECKIT_DISABLE_GEOCODER", "1")
    state_file = tmp_path / "cli_wind.json"

    # 1. Discover module from src/
    main(["module", "list", "--modules-dir", str(SRC_MODULES_DIR), "--json"])
    listed = json.loads(capsys.readouterr().out)
    assert any(m["name"] == "wind-criteria" and m["has_skill"] for m in listed["modules"])

    # 2. Init
    main(
        [
            "module",
            "wind-criteria",
            "init",
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--state",
            str(state_file),
            "--json",
        ]
    )
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["status"] == "NEEDS_INPUT"

    # 3. Set Oahu coordinates in one round-trip -> auto-resolves K_zt & Exposure
    patch = json.dumps(
        {
            "location": "21.33162, -157.87052",
            "basic_wind_speed_mph": 105.0,
            "risk_category": "II",
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
        }
    )
    main(
        [
            "module",
            "wind-criteria",
            "set",
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--state",
            str(state_file),
            "--patch",
            patch,
            "--source",
            "user_confirmed",
            "--json",
        ]
    )
    set_out = json.loads(capsys.readouterr().out)
    assert set_out["status"] == "COMPLETE"
    assert set_out["outputs"]["k_zt"] == pytest.approx(1.34, abs=1e-6)
    assert set_out["outputs"]["exposure_category"] == "B"

    # 4. Trace
    main(
        [
            "module",
            "wind-criteria",
            "trace",
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--state",
            str(state_file),
            "--json",
        ]
    )
    trace_out = json.loads(capsys.readouterr().out)
    assert trace_out["status"] == "COMPLETE"
    assert trace_out["fields"]["k_zt"]["source"] == "lookup_cached"
    assert trace_out["fields"]["exposure_category"]["source"] == "lookup_cached"

    # 5. Skill print & sync
    main(["module", "wind-criteria", "skill", "--modules-dir", str(SRC_MODULES_DIR)])
    assert "Wind Load Criteria" in capsys.readouterr().out

    main(
        [
            "skills",
            "sync",
            "--target",
            "gemini",
            "--dest",
            str(tmp_path),
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--json",
        ]
    )
    sync_out = json.loads(capsys.readouterr().out)
    assert any(item["module"] == "wind-criteria" for item in sync_out["installed"])
    assert (tmp_path / ".gemini" / "skills" / "wind-criteria" / "SKILL.md").exists()
