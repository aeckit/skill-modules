from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from aeckit.cli import main
from aeckit.runtime import ModuleEngine, StateStore, run_wizard
from design_criteria import (
    DesignCriteriaModule,
    build_usgs_asce7_22_url,
    parse_usgs_asce7_22_payload,
)

SRC_MODULES_DIR = Path(__file__).resolve().parents[1] / "src"


def _stub_geocoder(mapping: Dict[str, Tuple[float, float]]):
    def _lookup(address: str) -> Optional[Tuple[float, float]]:
        return mapping.get(address.strip().lower())

    return _lookup


def _stub_usgs(responses: Dict[str, Dict[str, Any]]):
    def _fetch(
        lat: float,
        lon: float,
        risk_category: str,
        site_class: str,
        title: str,
    ) -> Optional[Dict[str, Any]]:
        key = f"{round(lat, 2)}:{round(lon, 2)}:{risk_category}:{site_class}"
        return responses.get(key) or responses.get(site_class) or responses.get("default")

    return _fetch


def test_usgs_url_builder_and_payload_parser():
    url = build_usgs_asce7_22_url(21.274, -157.785, risk_category="II", site_class="DEFAULT", title="Masuda")
    assert url.startswith("https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?")
    assert "latitude=21.274000" in url
    assert "longitude=-157.785000" in url
    assert "riskCategory=II" in url
    assert "siteClass=Default" in url

    raw_payload = {
        "name": "ASCE7-22 Web Services",
        "request": {
            "referenceDocument": "ASCE7-22",
            "status": "success",
            "url": url,
        },
        "response": {
            "data": {
                "pgam": 0.35,
                "sms": 0.75,
                "sm1": 0.43,
                "sds": 0.50,
                "sd1": 0.29,
                "sdc": "D",
                "ss": 0.54,
                "s1": 0.15,
                "tl": 4,
                "ts": 0.568,
                "t0": 0.114,
            }
        },
    }
    parsed = parse_usgs_asce7_22_payload(raw_payload)
    assert parsed is not None
    assert parsed["s_ds"] == pytest.approx(0.50)
    assert parsed["s_d1"] == pytest.approx(0.29)
    assert parsed["s_s"] == pytest.approx(0.54)
    assert parsed["s_1"] == pytest.approx(0.15)
    assert parsed["t_l_sec"] == pytest.approx(4.0)
    assert parsed["pga_m"] == pytest.approx(0.35)
    assert parsed["usgs_sdc"] == "D"
    assert parsed["request_url"] == url

    # Error status returns None gracefully
    assert parse_usgs_asce7_22_payload({"request": {"status": "error"}, "response": {}}) is None


def test_masuda_oahu_single_round_trip_resolves_wind_seismic_and_gravity(tmp_path):
    proj_dir = tmp_path / "companies" / "demo" / "masuda-residence"
    proj_dir.mkdir(parents=True)
    proj_file = proj_dir / "project.json"
    proj_file.write_text(
        json.dumps({"id": "masuda-residence", "name": "Masuda Residence", "stories": 1}),
        encoding="utf-8",
    )

    geocoder = _stub_geocoder({"5066 kilauea avenue, honolulu, hi 96816": (21.269810, -157.794517)})
    usgs = _stub_usgs(
        {
            "DEFAULT": {
                "s_s": 0.54,
                "s_1": 0.15,
                "s_ms": 0.75,
                "s_m1": 0.43,
                "s_ds": 0.50,
                "s_d1": 0.28,
                "t_l_sec": 4.0,
                "pga_m": 0.35,
                "usgs_sdc": "D",
                "request_url": "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?mock=1",
            }
        }
    )

    store = StateStore(company_id="demo", project_id="masuda-residence", base_path=tmp_path / "companies")
    engine = ModuleEngine(DesignCriteriaModule(geocoder=geocoder, usgs_fetcher=usgs), store)

    # Init exposes only location as blocking; wind speed resolves on Oahu for Risk Category II
    init_out = engine.init()
    assert init_out["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in init_out["blocking_questions"]] == ["location"]
    confirmable_fields = [q["field"] for q in init_out["confirmable_defaults"]]
    assert "risk_category" in confirmable_fields
    assert "site_class" in confirmable_fields
    assert "lfrs_type" in confirmable_fields
    assert "roof_dead_load_psf" in confirmable_fields
    assert "has_elevated_floors" in confirmable_fields
    assert "has_garage" in confirmable_fields

    # Single round-trip without basic_wind_speed_mph auto-resolves Oahu wind speed, K_zt, Exposure, USGS seismic & gravity
    done = engine.set(
        {
            "location": "5066 Kilauea Avenue, Honolulu, HI 96816",
            "risk_category": "II",
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
            "site_class": "DEFAULT",
            "lfrs_type": "wood_shear",
            "roof_dead_load_psf": 15.0,
            "roof_live_use": "roofs_ordinary_flat_pitched_curved",
            "exterior_wall_dead_load_psf": 12.0,
            "attic_type": "uninhabitable_no_storage",
            "has_elevated_floors": False,
            "has_garage": True,
        },
        source="user_confirmed",
    )
    assert done["status"] == "COMPLETE"

    outputs = done["outputs"]
    assert outputs["risk_category"] == "II"
    assert outputs["latitude"] == pytest.approx(21.26981, abs=1e-5)
    assert outputs["longitude"] == pytest.approx(-157.794517, abs=1e-5)

    # Wind assertions (auto-resolved from aeclib Oahu grid including Risk Category II basic wind speed)
    assert outputs["wind"]["basic_wind_speed_mph"] == pytest.approx(144.91, abs=1e-6)
    assert outputs["wind"]["exposure_category"] == "B"
    assert outputs["wind"]["k_zt"] == pytest.approx(1.6, abs=1e-6)
    assert outputs["wind"]["k_d"] == 0.85
    assert outputs["wind"]["k_e"] == 1.0
    assert outputs["wind"]["gc_pi_pos"] == 0.18
    assert outputs["wind"]["gc_pi_neg"] == -0.18
    assert "wind-criteria-tools" in outputs["wind"]["verification_map_url"]

    # Seismic assertions (auto-resolved from USGS + aeclib)
    assert outputs["seismic"]["data_source"] == "usgs_asce7_22"
    assert outputs["seismic"]["risk_category"] == "II"
    assert outputs["seismic"]["site_class"] == "DEFAULT"
    assert outputs["seismic"]["s_ds"] == pytest.approx(0.50)
    assert outputs["seismic"]["s_d1"] == pytest.approx(0.28)
    assert outputs["seismic"]["t_l_sec"] == pytest.approx(4.0)
    assert outputs["seismic"]["importance_factor_ie"] == 1.0
    assert outputs["seismic"]["sdc"] == "D"
    assert outputs["seismic"]["lfrs_type"] == "wood_shear"
    assert outputs["seismic"]["r_factor"] == 6.5
    assert "usgs.gov" in outputs["seismic"]["usgs_request_url"]

    # Gravity assertions (1-story slab-on-grade + 2-car garage + uninhabitable attic)
    assert outputs["gravity"]["roof_dead_load_psf"] == 15.0
    assert outputs["gravity"]["roof_live_load_psf"] == 20.0
    assert outputs["gravity"]["exterior_wall_dead_load_psf"] == 12.0
    assert outputs["gravity"]["attic_live_load_psf"] == 10.0
    assert outputs["gravity"]["floor_system"] == "slab_on_grade"
    assert outputs["gravity"]["floor_live_load_psf"] is None
    assert outputs["gravity"]["garage_live_load_psf"] == 40.0
    assert outputs["gravity"]["garage_concentrated_load_lbs"] == 3000.0

    # Verify concise project.json SSoT & full report provenance
    saved = json.loads(proj_file.read_text(encoding="utf-8"))
    assert saved["stories"] == 1
    assert saved["design_criteria"]["risk_category"] == "II"
    assert saved["design_criteria"]["wind"]["basic_wind_speed_mph"] == pytest.approx(144.91, abs=1e-6)
    assert saved["design_criteria"]["seismic"]["sdc"] == "D"
    assert saved["design_criteria"]["gravity"]["roof_live_load_psf"] == 20.0
    assert "_modules" not in saved

    report_file = proj_dir / "reports" / "design_criteria.json"
    assert report_file.exists()
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["fields"]["basic_wind_speed_mph"]["source"] == "lookup_cached"
    assert report["fields"]["s_ds"]["source"] == "lookup_cached"
    assert report["fields"]["k_zt"]["source"] == "lookup_cached"
    assert report["fields"]["sdc"]["source"] == "derived"


def test_site_class_update_retriggers_usgs_and_site_class_f_rejected(tmp_path):
    store = StateStore(state_file=tmp_path / "site_class_edit.json")
    usgs = _stub_usgs(
        {
            "DEFAULT": {
                "s_s": 0.54,
                "s_1": 0.15,
                "s_ms": 0.75,
                "s_m1": 0.43,
                "s_ds": 0.50,
                "s_d1": 0.29,
                "t_l_sec": 4.0,
                "pga_m": 0.35,
                "usgs_sdc": "D",
                "request_url": "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?sc=Default",
            },
            "B": {
                "s_s": 0.54,
                "s_1": 0.15,
                "s_ms": 0.48,
                "s_m1": 0.14,
                "s_ds": 0.32,
                "s_d1": 0.09,
                "t_l_sec": 4.0,
                "pga_m": 0.20,
                "usgs_sdc": "B",
                "request_url": "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?sc=B",
            },
        }
    )
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=usgs), store)

    res1 = engine.set(
        {
            "location": "21.33162, -157.87052",
            "risk_category": "II",
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
            "site_class": "DEFAULT",
            "lfrs_type": "wood_shear",
            "roof_dead_load_psf": 15.0,
            "roof_live_use": "roofs_ordinary_flat_pitched_curved",
            "exterior_wall_dead_load_psf": 12.0,
            "attic_type": "uninhabitable_no_storage",
            "has_elevated_floors": False,
            "has_garage": True,
        },
        source="user_confirmed",
    )
    assert res1["status"] == "COMPLETE"
    assert res1["outputs"]["wind"]["basic_wind_speed_mph"] == pytest.approx(141.0, abs=1e-6)
    assert res1["outputs"]["seismic"]["sdc"] == "D"

    # Update site_class to B -> invalidates seismic_lookup and recomputes SDC B without re-asking anything
    res2 = engine.set({"site_class": "B"}, source="doc_extracted", ref="Geotech Report p.4")
    assert res2["status"] == "COMPLETE"
    assert res2["outputs"]["seismic"]["site_class"] == "B"
    assert res2["outputs"]["seismic"]["s_ds"] == pytest.approx(0.32)
    assert res2["outputs"]["seismic"]["sdc"] == "B"

    # Changing risk_category to III invalidates Oahu Risk-II wind speed and prompts for manual V
    res3 = engine.set({"risk_category": "III"}, source="user_input")
    assert res3["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in res3["blocking_questions"]] == ["basic_wind_speed_mph"]

    res4 = engine.set({"basic_wind_speed_mph": 150.0}, source="user_input")
    assert res4["status"] == "COMPLETE"
    assert res4["outputs"]["risk_category"] == "III"
    assert res4["outputs"]["wind"]["basic_wind_speed_mph"] == 150.0
    assert res4["outputs"]["seismic"]["importance_factor_ie"] == 1.25

    # Site Class F must be rejected with clear geotechnical hazard message
    with pytest.raises(ValueError, match="Site Class F"):
        engine.set({"site_class": "F"})


def test_unmapped_offline_fallback_and_elevated_two_story_floors(tmp_path):
    geocoder = _stub_geocoder({"denver, co": (39.7392, -104.9903)})
    # USGS returns None to simulate offline / API failure fallback
    engine = ModuleEngine(
        DesignCriteriaModule(geocoder=geocoder, usgs_fetcher=lambda *_: None),
        StateStore(state_file=tmp_path / "denver_offline.json"),
    )

    step1 = engine.set(
        {
            "location": "Denver, CO",
            "risk_category": "II",
            "use_conservative_ke": False,
            "enclosure_classification": "partially_enclosed",
            "site_class": "C",
            "lfrs_type": "wood_shear",
            "roof_dead_load_psf": 18.0,
            "roof_live_use": "roofs_ordinary_flat_pitched_curved",
            "exterior_wall_dead_load_psf": 14.0,
            "attic_type": "uninhabitable_with_storage",
            "has_elevated_floors": True,
            "has_garage": False,
        }
    )
    assert step1["status"] == "NEEDS_INPUT"
    blocking = [q["field"] for q in step1["blocking_questions"]]
    confirmable = [q["field"] for q in step1["confirmable_defaults"]]
    assert blocking == ["basic_wind_speed_mph", "exposure_category", "site_elevation_ft", "s_s", "s_1"]
    assert "isolated_hill_or_escarpment" in confirmable
    assert "t_l_sec" in confirmable
    assert "floor_dead_load_psf" in confirmable
    assert "floor_live_use" in confirmable

    # Provide unlocked manual inputs -> completes via aeclib two-period seismic fallback
    done = engine.set(
        {
            "basic_wind_speed_mph": 115.0,
            "exposure_category": "C",
            "site_elevation_ft": 5280.0,
            "isolated_hill_or_escarpment": False,
            "s_s": 0.18,
            "s_1": 0.06,
            "t_l_sec": 6.0,
            "floor_dead_load_psf": 15.0,
            "floor_live_use": "residential_other_areas",
        }
    )
    assert done["status"] == "COMPLETE"
    outputs = done["outputs"]
    assert outputs["wind"]["k_e"] == pytest.approx(0.8260, abs=1e-4)
    assert outputs["wind"]["gc_pi_pos"] == 0.55
    assert outputs["seismic"]["data_source"] == "aeclib_two_period_fallback"
    assert outputs["seismic"]["f_a"] is not None
    assert outputs["seismic"]["s_ds"] == pytest.approx(0.156, abs=1e-3)
    assert outputs["seismic"]["sdc"] == "A"
    assert outputs["gravity"]["floor_system"] == "elevated_framed"
    assert outputs["gravity"]["floor_dead_load_psf"] == 15.0
    assert outputs["gravity"]["floor_live_load_psf"] == 40.0
    assert outputs["gravity"]["attic_live_load_psf"] == 20.0
    assert outputs["gravity"]["garage_live_load_psf"] is None


def test_human_wizard_oahu_flow(tmp_path):
    usgs = _stub_usgs(
        {
            "DEFAULT": {
                "s_s": 0.54,
                "s_1": 0.15,
                "s_ms": 0.75,
                "s_m1": 0.43,
                "s_ds": 0.50,
                "s_d1": 0.29,
                "t_l_sec": 4.0,
                "pga_m": 0.35,
                "usgs_sdc": "D",
                "request_url": "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?mock=1",
            }
        }
    )
    store = StateStore(state_file=tmp_path / "wizard_design_criteria.json")
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=usgs), store)

    # On Oahu: direct coordinates + 'Y' to accept all defaults -> V, K_zt, Exposure, USGS all auto-resolve!
    answers = iter(["21.269810, -157.794517", "Y"])
    transcript: List[str] = []

    final = run_wizard(engine, input_fn=lambda _: next(answers), output_fn=transcript.append)
    assert final["status"] == "COMPLETE"
    assert final["outputs"]["wind"]["basic_wind_speed_mph"] == pytest.approx(144.91, abs=1e-6)
    assert final["outputs"]["seismic"]["sdc"] == "D"
    assert final["outputs"]["gravity"]["roof_live_load_psf"] == 20.0


def test_design_criteria_cli_end_to_end(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("AECKIT_DISABLE_GEOCODER", "1")
    monkeypatch.setenv("AECKIT_DISABLE_USGS", "1")
    state_file = tmp_path / "cli_design_criteria.json"

    # 1. Discover module from src/
    main(["module", "list", "--modules-dir", str(SRC_MODULES_DIR), "--json"])
    listed = json.loads(capsys.readouterr().out)
    assert any(m["name"] == "design-criteria" and m["has_skill"] for m in listed["modules"])

    # 2. Init
    main(
        [
            "module",
            "design-criteria",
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

    # 3. Set Oahu coordinates + offline manual s_s/s_1 (basic_wind_speed_mph auto-resolves from aeclib!)
    patch = json.dumps(
        {
            "location": "21.33162, -157.87052",
            "risk_category": "II",
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
            "site_class": "D",
            "lfrs_type": "wood_shear",
            "s_s": 0.54,
            "s_1": 0.15,
            "t_l_sec": 4.0,
            "roof_dead_load_psf": 15.0,
            "roof_live_use": "roofs_ordinary_flat_pitched_curved",
            "exterior_wall_dead_load_psf": 12.0,
            "attic_type": "uninhabitable_no_storage",
            "has_elevated_floors": False,
            "has_garage": True,
        }
    )
    main(
        [
            "module",
            "design-criteria",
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
    assert set_out["outputs"]["risk_category"] == "II"
    assert set_out["outputs"]["wind"]["basic_wind_speed_mph"] == pytest.approx(141.0, abs=1e-6)
    assert set_out["outputs"]["wind"]["k_zt"] == pytest.approx(1.34, abs=1e-6)
    assert set_out["outputs"]["wind"]["exposure_category"] == "B"
    assert set_out["outputs"]["seismic"]["sdc"] == "D"
    assert set_out["outputs"]["seismic"]["sdc_from_sds"] == "C"
    assert set_out["outputs"]["seismic"]["sdc_from_sd1"] == "D"
    assert set_out["outputs"]["gravity"]["roof_live_load_psf"] == 20.0

    # 4. Trace
    main(
        [
            "module",
            "design-criteria",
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
    assert trace_out["fields"]["sdc"]["source"] == "derived"

    # 5. Skill print & sync
    main(["module", "design-criteria", "skill", "--modules-dir", str(SRC_MODULES_DIR)])
    assert "Structural Design Criteria" in capsys.readouterr().out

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
    assert any(item["module"] == "design-criteria" for item in sync_out["installed"])
    assert (tmp_path / ".gemini" / "skills" / "design-criteria" / "SKILL.md").exists()
