from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from aeckit.runtime import ModuleEngine, StateStore
from design_criteria import DesignCriteriaModule

FIXTURES_COMPANIES_DIR = Path(__file__).resolve().parent / "fixtures" / "companies"


def _copy_fixture_companies(tmp_path: Path) -> Path:
    dest = tmp_path / "companies"
    shutil.copytree(FIXTURES_COMPANIES_DIR, dest)
    return dest


def test_fixture_oahu_1story_sog_is_complete_and_valid(tmp_path):
    base = _copy_fixture_companies(tmp_path)
    store = StateStore(company_id="synthetic", project_id="oahu-1story-sog", base_path=base)
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=lambda *_: None), store)

    trace = engine.trace()
    assert trace["status"] == "COMPLETE"
    out = trace["outputs"]
    assert out["building_type"] == "single_family_dwelling"
    assert out["risk_category"] == "II"
    assert out["wind"]["oahu_wind_method"] == "effective_wind_speed"
    assert out["wind"]["basic_wind_speed_mph"] == pytest.approx(141.0, abs=1e-6)
    assert out["wind"]["k_zt"] == 1.0
    assert out["wind"]["exposure_category"] == "B"
    assert out["wind"]["enclosure_classification"] == "enclosed"
    assert out["seismic"]["sdc"] == "D"
    assert out["seismic"]["lfrs_type"] == "wood_shear"
    assert out["gravity"]["roof_dead_load_psf"] == 18.0
    assert out["gravity"]["floor_system"] == "slab_on_grade"
    assert out["gravity"]["garage_live_load_psf"] == 40.0

    proj = json.loads((base / "synthetic" / "oahu-1story-sog" / "project.json").read_text(encoding="utf-8"))
    assert proj["design_criteria"]["risk_category"] == "II"
    assert "_modules" not in proj


def test_fixture_oahu_fresh_starts_with_single_blocking_question(tmp_path):
    base = _copy_fixture_companies(tmp_path)
    store = StateStore(company_id="synthetic", project_id="oahu-1story-sog-fresh", base_path=base)
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=lambda *_: None), store)

    init_out = engine.init()
    assert init_out["status"] == "NEEDS_INPUT"
    assert init_out["active_section"]["id"] == "site_and_occupancy"
    assert [q["field"] for q in init_out["blocking_questions"]] == ["location"]
    assert [q["field"] for q in init_out["confirmable_defaults"]] == ["building_type"]


def test_fixture_oahu_risk_iii_resumes_and_completes_with_manual_wind_speed(tmp_path):
    base = _copy_fixture_companies(tmp_path)
    store = StateStore(company_id="synthetic", project_id="oahu-risk-iii-community", base_path=base)
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=lambda *_: None), store)

    nxt = engine.next()
    assert nxt["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in nxt["blocking_questions"]] == ["basic_wind_speed_mph"]

    done = engine.set({"basic_wind_speed_mph": 150.0}, source="user_input")
    assert done["status"] == "COMPLETE"
    assert done["outputs"]["risk_category"] == "III"
    assert done["outputs"]["wind"]["basic_wind_speed_mph"] == 150.0
    assert done["outputs"]["wind"]["k_zt"] == pytest.approx(1.1, abs=1e-6)
    assert done["outputs"]["wind"]["exposure_category"] == "C"
    assert done["outputs"]["seismic"]["importance_factor_ie"] == 1.25
    assert done["outputs"]["gravity"]["attic_type"] == "none"


def test_fixture_oahu_sheltered_valley_preserves_kzt_below_one(tmp_path):
    base = _copy_fixture_companies(tmp_path)
    store = StateStore(company_id="synthetic", project_id="oahu-sheltered-valley", base_path=base)
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=lambda *_: None), store)

    trace = engine.trace()
    assert trace["status"] == "COMPLETE"
    assert trace["outputs"]["wind"]["oahu_wind_method"] == "nominal_v_with_kzt"
    assert trace["outputs"]["wind"]["k_zt"] == pytest.approx(0.9, abs=1e-6)
    assert trace["outputs"]["wind"]["basic_wind_speed_mph"] == pytest.approx(130.0, abs=1e-6)
    assert trace["outputs"]["seismic"]["site_class"] == "C"
    assert trace["outputs"]["seismic"]["sdc"] == "C"
    assert "Sheltered valley" in trace["fields"]["k_zt"]["notes"]


def test_fixture_mainland_2story_denver_elevated_floor_and_sdc_a(tmp_path):
    base = _copy_fixture_companies(tmp_path)
    store = StateStore(company_id="synthetic", project_id="mainland-2story-denver", base_path=base)
    engine = ModuleEngine(DesignCriteriaModule(geocoder=lambda _: None, usgs_fetcher=lambda *_: None), store)

    trace = engine.trace()
    assert trace["status"] == "COMPLETE"
    out = trace["outputs"]
    assert out["wind"]["k_e"] == pytest.approx(0.8260, abs=1e-4)
    assert out["wind"]["gc_pi_pos"] == 0.55
    assert out["wind"]["windborne_debris_region"] is False
    assert out["seismic"]["data_source"] == "aeclib_two_period_fallback"
    assert out["seismic"]["sdc"] == "A"
    assert out["seismic"]["lfrs_type"] is None
    assert out["gravity"]["floor_system"] == "elevated_framed"
    assert out["gravity"]["floor_dead_load_psf"] == 15.0
    assert out["gravity"]["floor_live_load_psf"] == 40.0
    assert out["gravity"]["attic_live_load_psf"] == 20.0
    assert out["gravity"]["garage_live_load_psf"] is None
