from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from aeckit.cli import main
from aeckit.runtime import ModuleEngine, StateStore, run_wizard
from design_criteria import (
    DesignCriteriaModule,
    ExteriorWallAssembly,
    FloorFraming,
    RoofCovering,
    RoofFraming,
    build_usgs_asce7_22_url,
    estimate_floor_dead_load,
    estimate_roof_dead_load,
    estimate_wall_dead_load,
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
        key = f"{risk_category}:{site_class}"
        return responses.get(key) or responses.get(site_class) or responses.get("default")

    return _fetch


OAHU_USGS_STUB = _stub_usgs(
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
            "request_url": "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?mock=default",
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
            "request_url": "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?mock=B",
        },
    }
)


def test_usgs_url_builder_and_payload_parser():
    url = build_usgs_asce7_22_url(21.274, -157.785, risk_category="II", site_class="DEFAULT", title="Masuda")
    assert url.startswith("https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate?")
    assert "latitude=21.274000" in url
    assert "longitude=-157.785000" in url
    assert "riskCategory=II" in url
    assert "siteClass=Default" in url

    raw_payload = {
        "name": "ASCE7-22 Web Services",
        "request": {"referenceDocument": "ASCE7-22", "status": "success", "url": url},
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
            }
        },
    }
    parsed = parse_usgs_asce7_22_payload(raw_payload)
    assert parsed is not None
    assert parsed["s_ds"] == pytest.approx(0.50)
    assert parsed["s_d1"] == pytest.approx(0.29)
    assert parsed["t_l_sec"] == pytest.approx(4.0)
    assert parse_usgs_asce7_22_payload({"request": {"status": "error"}, "response": {}}) is None


def test_branching_masuda_oahu_effective_wind_speed_and_assemblies(tmp_path):
    """Tests Branches 1, 2, 3 (V_eff -> K_zt=1.0), 4 (no geotech -> DEFAULT), 5 (SDC D -> LFRS), 6 (assemblies + PV)."""
    proj_dir = tmp_path / "companies" / "demo" / "masuda-residence"
    proj_dir.mkdir(parents=True)
    proj_file = proj_dir / "project.json"
    proj_file.write_text(json.dumps({"id": "masuda-residence", "stories": 1}), encoding="utf-8")

    geocoder = _stub_geocoder({"5066 kilauea avenue, honolulu, hi 96816": (21.269810, -157.794517)})
    store = StateStore(company_id="demo", project_id="masuda-residence", base_path=tmp_path / "companies")
    engine = ModuleEngine(DesignCriteriaModule(geocoder=geocoder, usgs_fetcher=OAHU_USGS_STUB), store)

    # Init: scoped to Section 1 (Site & Occupancy): only location (blocking) and building_type (default)!
    init_out = engine.init()
    assert init_out["status"] == "NEEDS_INPUT"
    assert init_out["active_section"]["id"] == "site_and_occupancy"
    assert [s["id"] for s in init_out["sections"]] == ["site_and_occupancy", "seismic", "wind", "gravity"]
    assert [q["field"] for q in init_out["blocking_questions"]] == ["location"]
    assert [q["field"] for q in init_out["confirmable_defaults"]] == ["building_type"]

    # Turn 1: Provide location & building/geotech/assembly profile -> advances through Sec 1 to Sec 2 (Seismic: LFRS)!
    turn1 = engine.set(
        {
            "location": "5066 Kilauea Avenue, Honolulu, HI 96816",
            "building_type": "single_family_dwelling",
            "has_geotech_report": False,
            "use_conservative_ke": True,
            "roof_covering": "standing_seam_metal",
            "roof_framing": "prefab_trusses_with_ceiling",
            "has_solar_pv": True,
            "exterior_wall_construction": "wood_frame_siding_or_efs",
            "has_elevated_floors": False,
            "has_garage": True,
        },
        source="user_confirmed",
    )
    assert turn1["status"] == "NEEDS_INPUT"
    assert turn1["active_section"]["id"] == "seismic"
    assert turn1["blocking_questions"] == []
    assert [q["field"] for q in turn1["confirmable_defaults"]] == ["lfrs_type"]
    # Risk Category II, Site Class DEFAULT, SDC D, and Roof Dead = 2 + 13 + 3 = 18 psf already resolved!
    assert turn1["resolved"]["risk_category"] == "II"
    assert turn1["resolved"]["site_class"] == "DEFAULT"
    assert turn1["resolved"]["sdc"] == "D"
    assert turn1["resolved"]["roof_dead_load_psf"] == 18.0
    assert turn1["resolved"]["exterior_wall_dead_load_psf"] == 12.0

    # Turn 2: Confirm LFRS + Oahu wind method + attic -> unlocks WDR opening protection inside Wind section
    turn2 = engine.set(
        {
            "lfrs_type": "wood_shear",
            "oahu_wind_method": "effective_wind_speed",
            "attic_type": "uninhabitable_no_storage",
        },
        source="user_confirmed",
    )
    assert turn2["status"] == "NEEDS_INPUT"
    assert turn2["active_section"]["id"] == "wind"
    assert [q["field"] for q in turn2["confirmable_defaults"]] == ["openings_protected_windborne_debris"]
    assert turn2["resolved"]["basic_wind_speed_mph"] == pytest.approx(144.91, abs=1e-6)
    assert turn2["resolved"]["k_zt"] == 1.0  # No topographic double-counting!

    # Turn 3: Protected openings -> enclosed (GC_pi = +/-0.18) -> COMPLETE!
    done = engine.set({"openings_protected_windborne_debris": True}, source="doc_extracted")
    assert done["status"] == "COMPLETE"
    out = done["outputs"]
    assert out["risk_category"] == "II"
    assert out["wind"]["basic_wind_speed_mph"] == pytest.approx(144.91, abs=1e-6)
    assert out["wind"]["k_zt"] == 1.0
    assert out["wind"]["exposure_category"] == "B"
    assert out["wind"]["enclosure_classification"] == "enclosed"
    assert out["wind"]["gc_pi_pos"] == 0.18
    assert out["wind"]["windborne_debris_region"] is True
    assert any(a["code"] == "oahu_effective_wind_speed_kzt_unity" for a in out["wind"]["advisories"])
    assert out["seismic"]["sdc"] == "D"
    assert out["seismic"]["r_factor"] == 6.5
    assert any(a["code"] == "sdc_high_seismic_detailing" for a in out["seismic"]["advisories"])
    assert out["gravity"]["roof_dead_load_psf"] == 18.0
    assert out["gravity"]["exterior_wall_dead_load_psf"] == 12.0
    assert out["gravity"]["roof_live_load_psf"] == 20.0
    assert out["gravity"]["attic_live_load_psf"] == 10.0

    # Verify clean project.json SSoT + reports/
    saved = json.loads(proj_file.read_text(encoding="utf-8"))
    assert saved["design_criteria"]["risk_category"] == "II"
    assert "_modules" not in saved
    assert (proj_dir / "reports" / "design_criteria.json").exists()


def test_branch_oahu_nominal_v_with_kzt_and_unprotected_openings_safe_room(tmp_path):
    """Tests Branch 3 (nominal_v_with_kzt -> K_zt from grid + manual V) & Branch 2 (unprotected openings -> partially_enclosed)."""
    store = StateStore(state_file=tmp_path / "nominal_v.json")
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=OAHU_USGS_STUB), store)

    # Sheltered Oahu valley (21.41, -157.82): grid K_zt = 0.90, Exposure B
    step1 = engine.set(
        {
            "location": "21.41, -157.82",
            "building_type": "single_family_dwelling",
            "has_geotech_report": False,
            "lfrs_type": "wood_shear",
            "oahu_wind_method": "nominal_v_with_kzt",
            "use_conservative_ke": True,
            "roof_covering": "clay_or_concrete_tile",
            "roof_framing": "exposed_rafters_vaulted",
            "has_solar_pv": False,
            "exterior_wall_construction": "cmu_masonry",
            "has_elevated_floors": False,
            "has_garage": False,
        }
    )
    # nominal_v_with_kzt unlocks manual basic_wind_speed_mph, and exposed_rafters_vaulted skips attic_type!
    assert step1["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in step1["blocking_questions"]] == ["basic_wind_speed_mph"]
    assert "attic_type" not in [q["field"] for q in step1["confirmable_defaults"]]
    assert step1["resolved"]["k_zt"] == pytest.approx(0.9, abs=1e-6)
    assert step1["resolved"]["roof_dead_load_psf"] == 20.0  # tile (10) + vaulted rafters (10)
    assert step1["resolved"]["exterior_wall_dead_load_psf"] == 55.0  # CMU

    # Supply nominal V = 130 mph + unprotected openings -> partially_enclosed + Safe Room warning
    done = engine.set({"basic_wind_speed_mph": 130.0, "openings_protected_windborne_debris": False})
    assert done["status"] == "COMPLETE"
    out = done["outputs"]
    assert out["wind"]["basic_wind_speed_mph"] == 130.0
    assert out["wind"]["k_zt"] == pytest.approx(0.9, abs=1e-6)
    assert out["wind"]["enclosure_classification"] == "partially_enclosed"
    assert out["wind"]["gc_pi_pos"] == 0.55
    assert any(a["code"] == "windborne_debris_unprotected_openings" for a in out["wind"]["advisories"])
    assert out["gravity"]["attic_type"] == "none"
    assert out["gravity"]["attic_live_load_psf"] == 0.0


def test_branch_geotech_site_class_f_and_assembly_building_risk_iii(tmp_path):
    """Tests Branch 1 (assembly -> Risk Cat III), Branch 4 (geotech=True -> Site Class F -> site-specific S_DS/S_D1)."""
    store = StateStore(state_file=tmp_path / "site_class_f.json")
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=OAHU_USGS_STUB), store)

    # Assembly building on Oahu -> Risk Category III -> skips Oahu Risk II wind method, unlocks manual V & Site Class
    step1 = engine.set(
        {
            "location": "21.3972, -157.7394",
            "building_type": "assembly",
            "has_geotech_report": True,
            "use_conservative_ke": True,
            "roof_covering": "membrane_flat",
            "roof_framing": "exposed_rafters_vaulted",
            "has_solar_pv": False,
            "exterior_wall_construction": "wood_frame_stucco",
            "has_elevated_floors": False,
            "has_garage": False,
        }
    )
    assert step1["status"] == "NEEDS_INPUT"
    # Section-scoped: Seismic section is active first -> asks site_class
    assert step1["active_section"]["id"] == "seismic"
    assert [q["field"] for q in step1["blocking_questions"]] == ["site_class"]
    assert step1["resolved"]["risk_category"] == "III"
    assert step1["resolved"]["k_zt"] == pytest.approx(1.1, abs=1e-6)
    assert step1["resolved"]["exposure_category"] == "C"

    # Choose Site Class F -> unlocks site-specific s_ds, s_d1 (bypasses USGS)
    step2 = engine.set({"site_class": "F"})
    assert step2["status"] == "NEEDS_INPUT"
    assert step2["active_section"]["id"] == "seismic"
    assert [q["field"] for q in step2["blocking_questions"]] == ["s_ds", "s_d1"]

    # Provide site-specific geotech S_DS, S_D1 -> SDC D -> unlocks LFRS in Seismic section
    step3 = engine.set({"s_ds": 0.62, "s_d1": 0.34, "t_l_sec": 4.0}, source="doc_extracted")
    assert step3["status"] == "NEEDS_INPUT"
    assert step3["active_section"]["id"] == "seismic"
    assert [q["field"] for q in step3["confirmable_defaults"]] == ["lfrs_type"]

    # Confirm LFRS -> advances to Wind section -> asks manual basic_wind_speed_mph (Risk Cat III)
    step4 = engine.set({"lfrs_type": "steel_scbf"}, source="user_input")
    assert step4["status"] == "NEEDS_INPUT"
    assert step4["active_section"]["id"] == "wind"
    assert [q["field"] for q in step4["blocking_questions"]] == ["basic_wind_speed_mph"]

    done = engine.set({"basic_wind_speed_mph": 150.0, "openings_protected_windborne_debris": True}, source="user_input")
    assert done["status"] == "COMPLETE"
    out = done["outputs"]
    assert out["risk_category"] == "III"
    assert out["seismic"]["data_source"] == "site_specific_geotech"
    assert out["seismic"]["site_class"] == "F"
    assert out["seismic"]["s_ds"] == 0.62
    assert out["seismic"]["s_d1"] == 0.34
    assert out["seismic"]["importance_factor_ie"] == 1.25
    assert out["seismic"]["sdc"] == "D"
    assert out["seismic"]["r_factor"] == 6.0


def test_branch_mainland_sdc_a_skips_lfrs_and_elevated_floor_assembly(tmp_path):
    """Tests Branch 5 (SDC A skips LFRS), Branch 2 (non-WDR skips opening protection), Branch 6 (elevated floors + override)."""
    geocoder = _stub_geocoder({"denver, co": (39.7392, -104.9903)})
    engine = ModuleEngine(
        DesignCriteriaModule(geocoder=geocoder, usgs_fetcher=lambda *_: None),
        StateStore(state_file=tmp_path / "denver_sdc_a.json"),
    )

    step1 = engine.set(
        {
            "location": "Denver, CO",
            "building_type": "single_family_dwelling",
            "has_geotech_report": True,
            "site_class": "C",
            "use_conservative_ke": False,
            "roof_covering": "asphalt_shingle",
            "roof_framing": "prefab_trusses_with_ceiling",
            "has_solar_pv": False,
            "exterior_wall_construction": "wood_frame_siding_or_efs",
            "has_elevated_floors": True,
            "has_garage": False,
        }
    )
    assert step1["status"] == "NEEDS_INPUT"
    # Section-scoped: Seismic section active first -> asks s_s, s_1
    assert step1["active_section"]["id"] == "seismic"
    assert [q["field"] for q in step1["blocking_questions"]] == ["s_s", "s_1"]

    # Provide Denver seismic (low -> SDC A skips LFRS!) -> advances to Wind section!
    step1b = engine.set({"s_s": 0.18, "s_1": 0.06, "t_l_sec": 6.0})
    assert step1b["status"] == "NEEDS_INPUT"
    assert step1b["active_section"]["id"] == "wind"
    assert step1b["resolved"]["sdc"] == "A"
    assert [q["field"] for q in step1b["blocking_questions"]] == [
        "basic_wind_speed_mph",
        "exposure_category",
        "site_elevation_ft",
    ]

    # Provide Wind inputs (V = 115 mph < 130 -> non-WDR, skips opening protection and asks enclosure_classification!)
    step2 = engine.set(
        {
            "basic_wind_speed_mph": 115.0,
            "exposure_category": "C",
            "isolated_hill_or_escarpment": False,
            "site_elevation_ft": 5280.0,
            "attic_type": "uninhabitable_with_storage",
            "floor_framing_type": "wood_with_lightweight_concrete",
        }
    )
    assert step2["status"] == "NEEDS_INPUT"
    assert step2["active_section"]["id"] == "wind"
    assert [q["field"] for q in step2["confirmable_defaults"]] == ["enclosure_classification"]
    assert step2["resolved"]["floor_dead_load_psf"] == 30.0

    # Complete and also verify explicit roof_dead_load_psf override is preserved
    done = engine.set({"enclosure_classification": "enclosed", "roof_dead_load_psf": 22.0})
    assert done["status"] == "COMPLETE"
    out = done["outputs"]
    assert out["wind"]["windborne_debris_region"] is False
    assert out["wind"]["openings_protected_windborne_debris"] is None
    assert out["wind"]["k_e"] == pytest.approx(0.8260, abs=1e-4)
    assert out["seismic"]["sdc"] == "A"
    assert out["seismic"]["lfrs_type"] is None
    assert out["seismic"]["r_factor"] is None
    assert any(a["code"] == "sdc_a_minimal_seismic" for a in out["seismic"]["advisories"])
    assert out["gravity"]["roof_dead_load_psf"] == 22.0  # explicit override preserved
    assert out["gravity"]["floor_dead_load_psf"] == 30.0
    assert out["gravity"]["floor_live_load_psf"] == 40.0


def test_human_wizard_oahu_branching_flow_with_address_prefill(tmp_path):
    state_file = tmp_path / "oahu_test_state.json"
    state_file.write_text(json.dumps({"address": "5066 Kilauea Avenue, Honolulu, HI 96816"}), encoding="utf-8")

    geocoder = _stub_geocoder({"5066 kilauea avenue, honolulu, hi 96816": (21.269810, -157.794517)})
    store = StateStore(state_file=state_file)
    engine = ModuleEngine(DesignCriteriaModule(geocoder=geocoder, usgs_fetcher=OAHU_USGS_STUB), store)

    # Section 1 (Site & Occupancy): address auto-prefilled from oahu_test_state.json -> Y
    # Section 2 (Seismic): has_geotech_report -> Y, then lfrs_type (SDC D) -> Y
    # Section 3 (Wind): oahu_wind_method & use_conservative_ke -> Y, then openings_protected -> Y
    # Section 4 (Gravity): assemblies -> Y, then attic_type -> Y
    # Final Review: Y to save to oahu_test_state.json
    answers = iter(["Y", "Y", "Y", "Y", "Y", "Y", "Y", "Y"])
    transcript: List[str] = []

    final = run_wizard(engine, input_fn=lambda _: next(answers), output_fn=transcript.append)
    assert final["status"] == "COMPLETE"
    assert final["outputs"]["wind"]["basic_wind_speed_mph"] == pytest.approx(144.91, abs=1e-6)
    assert final["outputs"]["wind"]["k_zt"] == 1.0
    assert final["outputs"]["seismic"]["sdc"] == "D"
    assert final["outputs"]["gravity"]["roof_dead_load_psf"] == 15.0

    full_out = "\n".join(transcript)
    assert "This module will help you define `design_criteria`" in full_out
    assert "oahu_test_state.json#address" in full_out
    assert "[1/4] Site & Occupancy" in full_out
    assert "[2/4] Seismic Criteria" in full_out
    assert "[3/4] Wind Criteria" in full_out
    assert "[4/4] Gravity Loads" in full_out
    assert "FINAL REVIEW" in full_out

    disk = json.loads(state_file.read_text(encoding="utf-8"))
    assert disk["address"] == "5066 Kilauea Avenue, Honolulu, HI 96816"
    assert disk["design_criteria"]["risk_category"] == "II"
    assert "_modules" not in disk


def test_design_criteria_cli_end_to_end(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("AECKIT_DISABLE_GEOCODER", "1")
    monkeypatch.setenv("AECKIT_DISABLE_USGS", "1")
    state_file = tmp_path / "cli_design_criteria.json"

    main(["module", "list", "--modules-dir", str(SRC_MODULES_DIR), "--json"])
    listed = json.loads(capsys.readouterr().out)
    assert any(m["name"] == "design-criteria" and m["has_skill"] for m in listed["modules"])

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

    patch = json.dumps(
        {
            "location": "21.33162, -157.87052",
            "building_type": "single_family_dwelling",
            "has_geotech_report": False,
            "s_s": 0.54,
            "s_1": 0.15,
            "t_l_sec": 4.0,
            "lfrs_type": "wood_shear",
            "oahu_wind_method": "effective_wind_speed",
            "openings_protected_windborne_debris": True,
            "use_conservative_ke": True,
            "roof_covering": "standing_seam_metal",
            "roof_framing": "prefab_trusses_with_ceiling",
            "has_solar_pv": True,
            "exterior_wall_construction": "wood_frame_siding_or_efs",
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
    assert set_out["outputs"]["wind"]["k_zt"] == 1.0
    assert set_out["outputs"]["wind"]["exposure_category"] == "B"
    assert set_out["outputs"]["seismic"]["sdc"] == "D"
    assert set_out["outputs"]["gravity"]["roof_dead_load_psf"] == 18.0

    # Verify clean standalone JSON with NO _modules
    disk = json.loads(state_file.read_text(encoding="utf-8"))
    assert "_modules" not in disk
    assert disk["design_criteria"]["risk_category"] == "II"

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
    assert trace_out["fields"]["basic_wind_speed_mph"]["source"] == "lookup_cached"
    assert trace_out["fields"]["roof_dead_load_psf"]["source"] == "derived"

    main(["module", "design-criteria", "skill", "--modules-dir", str(SRC_MODULES_DIR)])
    assert "Structural Design Criteria" in capsys.readouterr().out


def test_residential_assembly_dead_loads_compose_aeclib_materials():
    roof = estimate_roof_dead_load(
        RoofCovering.STANDING_SEAM_METAL,
        RoofFraming.PREFAB_TRUSSES_WITH_CEILING,
        has_solar_pv=True,
    )
    assert roof["psf"] == pytest.approx(18.0)
    assert sum(c["psf"] for c in roof["components"]) == pytest.approx(18.0)
    assert any("ASCE 7-22 Table C3.1-1a" in ref for ref in roof["code_refs"])

    assert estimate_roof_dead_load("asphalt_shingle", "conventional_rafters_with_ceiling")["psf"] == pytest.approx(16.0)
    assert estimate_roof_dead_load("membrane_flat", "exposed_rafters_vaulted", has_solar_pv=True)["psf"] == pytest.approx(17.0)
    assert estimate_roof_dead_load("clay_or_concrete_tile", "exposed_rafters_vaulted")["psf"] == pytest.approx(20.0)

    assert estimate_wall_dead_load(ExteriorWallAssembly.WOOD_FRAME_SIDING_OR_EFS)["psf"] == pytest.approx(12.0)
    assert estimate_wall_dead_load(ExteriorWallAssembly.WOOD_FRAME_STUCCO)["psf"] == pytest.approx(18.0)
    assert estimate_wall_dead_load(ExteriorWallAssembly.CMU_MASONRY)["psf"] == pytest.approx(55.0)

    assert estimate_floor_dead_load(FloorFraming.WOOD_JOIST_OR_TRUSS)["psf"] == pytest.approx(15.0)
    assert estimate_floor_dead_load(FloorFraming.WOOD_WITH_LIGHTWEIGHT_CONCRETE)["psf"] == pytest.approx(30.0)
    assert estimate_floor_dead_load(FloorFraming.CONCRETE_SLAB)["psf"] == pytest.approx(75.0)
