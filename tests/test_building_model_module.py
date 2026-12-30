from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, Sequence

import pytest

from aeckit.cli import main
from aeckit.runtime import ModuleEngine, StateStore
from aeclib_schema.building.models import BuildingModel
from building_model import (
    BuildingModelModule,
    analyze_building_model,
    build_verification_viz_url,
    compute_model_sha256,
    decode_verification_viz_hash,
    parse_architectural_length,
)

SRC_MODULES_DIR = Path(__file__).resolve().parents[1] / "src"


def _sample_2br_907sf_model() -> Dict[str, Any]:
    """Minimal structural geometry extracted from the 22' x 40' 2-Bedroom (907 SF) floor plan."""
    return {
        "schema": "aeclib.building/v0",
        "units": "ft",
        "metadata": {
            "title": "2 Bedroom Unit (907 SF)",
            "source": "screenshot",
            "notes": "22x40 grid box; assumed 9 ft plate height and 4:12 gable roof with girder along Grid 2.",
        },
        "levels": [
            {"id": "L1", "label": "Level 1", "elevation": 0.0},
            {"id": "ROOF", "label": "Roof Eave", "elevation": 9.0},
        ],
        "grids": {
            "x": [
                {"id": "3", "pos": 0.0},
                {"id": "2", "pos": 11.0},
                {"id": "1", "pos": 22.0},
            ],
            "y": [
                {"id": "C", "pos": 0.0},
                {"id": "B", "pos": 10.0},
                {"id": "A", "pos": 40.0},
            ],
        },
        "plates": [
            {
                "id": "floor_L1",
                "level_id": "L1",
                "kind": "floor",
                "polygon": [[0.0, 0.0], [22.0, 0.0], [22.0, 40.0], [0.0, 40.0]],
                "span_dir": "x",
            },
            {
                "id": "roof_main",
                "level_id": "ROOF",
                "kind": "roof",
                "polygon": [[0.0, 0.0], [22.0, 0.0], [22.0, 40.0], [0.0, 40.0]],
                "span_dir": "x",
                "roof": {
                    "type": "gable",
                    "pitch_deg": 18.4,
                    "ridge_dir": "y",
                    "overhang": 1.0,
                },
            },
        ],
        "walls": [
            {"id": "W_3_west", "level_id": "L1", "start": [0.0, 0.0], "end": [0.0, 40.0], "grid_ref": "3", "role": "exterior", "structural_role": "both"},
            {"id": "W_1_east", "level_id": "L1", "start": [22.0, 0.0], "end": [22.0, 40.0], "grid_ref": "1", "role": "exterior", "structural_role": "both"},
            {"id": "W_C_south", "level_id": "L1", "start": [0.0, 0.0], "end": [22.0, 0.0], "grid_ref": "C", "role": "exterior", "structural_role": "shear"},
            {"id": "W_A_north", "level_id": "L1", "start": [0.0, 40.0], "end": [22.0, 40.0], "grid_ref": "A", "role": "exterior", "structural_role": "shear"},
            {"id": "W_2_south", "level_id": "L1", "start": [11.0, 0.0], "end": [11.0, 12.5], "grid_ref": "2", "role": "interior", "structural_role": "both"},
            {"id": "W_2_north", "level_id": "L1", "start": [11.0, 27.5], "end": [11.0, 40.0], "grid_ref": "2", "role": "interior", "structural_role": "both"},
            {"id": "W_B_bed_s", "level_id": "L1", "start": [11.0, 10.0], "end": [22.0, 10.0], "grid_ref": "B", "role": "interior", "structural_role": "partition"},
            {"id": "W_bed_n", "level_id": "L1", "start": [11.0, 30.0], "end": [22.0, 30.0], "grid_ref": "A", "role": "interior", "structural_role": "partition"},
            {"id": "W_bath_n", "level_id": "L1", "start": [0.0, 8.0], "end": [6.0, 8.0], "role": "interior", "structural_role": "partition"},
        ],
        "beams": [
            {"id": "B_2_living", "level_id": "ROOF", "start": [11.0, 12.5], "end": [11.0, 27.5], "grid_ref": "2", "role": "gravity"},
        ],
        "columns": [
            {"id": "C_2S", "level_id": "L1", "pos": [11.0, 12.5]},
            {"id": "C_2N", "level_id": "L1", "pos": [11.0, 27.5]},
        ],
    }


def _sample_2br_907sf_patch(output_dir: Path) -> Dict[str, Any]:
    model = _sample_2br_907sf_model()
    return {
        "title": "2 Bedroom Unit (907 SF)",
        "input_mode": "inline",
        "source_kind": "screenshot",
        "source_image_path": "2br-907sf-plan.jpg",
        "notes": "22x40 grid box; assumed 9 ft plate height and 4:12 gable roof with girder along Grid 2.",
        "has_reference_area": True,
        "reference_area_sf": 907.0,
        "grids_json": json.dumps(model["grids"]),
        "levels_json": json.dumps(model["levels"]),
        "plates_json": json.dumps(model["plates"]),
        "walls_json": json.dumps(model["walls"]),
        "beams_json": json.dumps(model["beams"]),
        "columns_json": json.dumps(model["columns"]),
        "output_dir": str(output_dir),
        "render_views": "plan,elev,iso",
        "render_theme": "light",
        "iso_corner": "SW",
        "elevation_dir": "south",
    }


def test_parse_architectural_length_conversions() -> None:
    assert parse_architectural_length("12'-9\"") == pytest.approx(12.75)
    assert parse_architectural_length("37'-4\"") == pytest.approx(37.3333)
    assert parse_architectural_length("9'-8 1/2\"") == pytest.approx(9.7083)
    assert parse_architectural_length("18\"") == pytest.approx(1.5)
    assert parse_architectural_length("10.5'") == pytest.approx(10.5)
    assert parse_architectural_length("29.0") == pytest.approx(29.0)
    assert parse_architectural_length("12 ft 6 in") == pytest.approx(12.5)
    assert parse_architectural_length("-2'-6\"") == pytest.approx(-2.5)

    with pytest.raises(ValueError):
        parse_architectural_length("not a dimension")


def test_verification_viz_url_round_trip_and_size_fallback() -> None:
    model = _sample_2br_907sf_model()
    url, embedded = build_verification_viz_url(model)
    assert embedded is True
    assert url.startswith("https://aeclib.github.io/aecviz/#z=")
    token = url.split("#z=", 1)[1]
    assert "+" not in token and "/" not in token and "=" not in token
    assert decode_verification_viz_hash(url) == model

    fallback_url, fallback_embedded = build_verification_viz_url(model, max_hash_chars=10)
    assert fallback_embedded is False
    assert fallback_url == "https://aeclib.github.io/aecviz/"


def test_analyze_building_model_sanity_checks() -> None:
    raw = _sample_2br_907sf_model()
    model = BuildingModel.from_dict(raw)

    # 880 SF vs 907 SF reference (~3.0% delta, within 5% threshold) -> zero warnings
    clean = analyze_building_model(model, reference_area_sf=907.0)
    assert clean["advisories"] == []
    assert clean["summary"]["floor_area_sf"] == pytest.approx(880.0)
    assert clean["summary"]["roof_area_sf"] == pytest.approx(880.0)
    assert clean["summary"]["stories"] == 1
    assert clean["summary"]["bounding_box_ft"]["length_x"] == pytest.approx(22.0)
    assert clean["summary"]["bounding_box_ft"]["width_y"] == pytest.approx(40.0)

    # Introduce area delta, ridge elevation mismatch, grid snap drift, and embedded unit load
    mutated = copy.deepcopy(raw)
    mutated["walls"][4]["top_elevation"] = 16.0  # gable ridge at x=11 expects 9 + 11*tan(18.4)=12.66 ft
    mutated["walls"][0]["start"] = [0.1, 0.0]  # 0.1 ft drift from X-grid 3 (0.0)
    mutated["plates"][0]["dead_psf"] = 15.0
    flagged = analyze_building_model(BuildingModel.from_dict(mutated), reference_area_sf=1200.0)
    codes = {a["code"] for a in flagged["advisories"]}
    assert "area_reconciliation_delta" in codes
    assert "roof_pitch_elevation_mismatch" in codes
    assert "grid_snap_drift" in codes
    assert "embedded_unit_loads_present" in codes


def test_staged_inline_gating_stub_render_and_verification(tmp_path: Path) -> None:
    calls = []

    def _stub_renderer(
        model_json_path: Path,
        output_dir: Path,
        views: Sequence[str] = ("plan",),
        **kwargs,
    ) -> Dict[str, str]:
        calls.append((model_json_path, list(views), kwargs))
        out: Dict[str, str] = {}
        for v in views:
            svg_path = output_dir / f"{v}.svg"
            svg_path.write_text("<svg></svg>", encoding="utf-8")
            out[v] = str(svg_path)
        return out

    store = StateStore(state_file=tmp_path / "state.json")
    engine = ModuleEngine(BuildingModelModule(renderer=_stub_renderer), store)

    init_out = engine.init()
    assert init_out["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in init_out["blocking_questions"]] == ["title"]

    out_dir = tmp_path / "out"
    review = engine.set(_sample_2br_907sf_patch(out_dir), source="doc_extracted")
    assert review["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in review["blocking_questions"]] == ["geometry_verified"]
    assert review["resolved"]["verification_viz_url"].startswith("https://aeclib.github.io/aecviz/#z=")
    assert (out_dir / "building_model.json").is_file()

    # Rejecting geometry_verified=False guides user back to editing
    with pytest.raises(ValueError, match="geometry_verified must be true"):
        engine.set({"geometry_verified": False}, source="user_confirmed")

    done = engine.set({"geometry_verified": True}, source="user_confirmed")
    assert done["status"] == "COMPLETE"
    assert done["outputs"]["schema"] == "aeclib.building/v0"
    assert done["outputs"]["verified"] is True
    assert done["outputs"]["model_path"] == "building_model.json"
    assert done["outputs"]["summary"]["floor_area_sf"] == pytest.approx(880.0)
    assert done["outputs"]["summary"]["wall_count"] == 9
    assert done["outputs"]["summary"]["beam_count"] == 1
    assert done["outputs"]["summary"]["column_count"] == 2
    assert len(calls) >= 1


def test_file_mode_next_to_project_json_and_stale_hash_guard(tmp_path: Path) -> None:
    proj_dir = tmp_path / "companies" / "demo" / "unit-2br"
    proj_dir.mkdir(parents=True)
    proj_file = proj_dir / "project.json"
    proj_file.write_text(json.dumps({"id": "unit-2br", "name": "2BR Unit"}), encoding="utf-8")

    model_data = _sample_2br_907sf_model()
    building_file = proj_dir / "building_model.json"
    building_file.write_text(json.dumps(model_data, indent=2), encoding="utf-8")

    store = StateStore(company_id="demo", project_id="unit-2br", base_path=tmp_path / "companies")
    engine = ModuleEngine(BuildingModelModule(), store)

    step1 = engine.set(
        {
            "title": "2 Bedroom Unit (907 SF)",
            "input_mode": "file",
            "source_kind": "screenshot",
            "source_image_path": "2br-907sf-plan.jpg",
            "has_reference_area": True,
            "reference_area_sf": 907.0,
            "model_path": str(building_file),
            "output_dir": str(proj_dir / "reports" / "views"),
            "render_views": "none",
            "render_theme": "light",
            "iso_corner": "SW",
            "elevation_dir": "south",
        },
        source="doc_extracted",
    )
    assert step1["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in step1["blocking_questions"]] == ["geometry_verified"]
    old_hash = step1["resolved"]["model_sha256"]
    assert old_hash == compute_model_sha256(BuildingModel.from_dict(model_data).to_dict())

    # Simulate user modifying building_model.json (e.g. downloading from aecviz) without re-validating
    edited = copy.deepcopy(model_data)
    edited["metadata"]["notes"] = "Adjusted grid in aecviz"
    building_file.write_text(json.dumps(edited, indent=2), encoding="utf-8")

    with pytest.raises(ValueError, match="Stale verification detected"):
        engine.set({"geometry_verified": True}, source="user_confirmed")

    # Re-submitting model_path refreshes hash and verification URL
    refreshed = engine.set({"model_path": str(building_file)}, source="user_confirmed")
    assert refreshed["status"] == "NEEDS_INPUT"
    assert refreshed["resolved"]["model_sha256"] != old_hash

    done = engine.set({"geometry_verified": True}, source="user_confirmed")
    assert done["status"] == "COMPLETE"

    saved_ssot = json.loads(proj_file.read_text(encoding="utf-8"))
    assert saved_ssot["building_model"]["model_path"] == "building_model.json"
    assert saved_ssot["building_model"]["verified"] is True
    assert "walls" not in saved_ssot["building_model"]
    assert json.loads(building_file.read_text(encoding="utf-8")) == edited


def test_legacy_building_json_collision_guard(tmp_path: Path) -> None:
    proj_dir = tmp_path / "companies" / "demo" / "collision-check"
    proj_dir.mkdir(parents=True)
    (proj_dir / "project.json").write_text(json.dumps({"id": "collision-check"}), encoding="utf-8")
    colliding_file = proj_dir / "building.json"
    colliding_file.write_text(json.dumps(_sample_2br_907sf_model()), encoding="utf-8")

    store = StateStore(state_file=proj_dir / "project.json")
    engine = ModuleEngine(BuildingModelModule(), store)
    with pytest.raises(ValueError, match="legacy project SSoT alias"):
        engine.set(
            {
                "title": "Collision Test",
                "input_mode": "file",
                "source_kind": "screenshot",
                "source_image_path": "plan.png",
                "has_reference_area": False,
                "model_path": str(colliding_file),
            },
            source="doc_extracted",
        )


def test_rejects_invalid_topological_references(tmp_path: Path) -> None:
    def _noop_renderer(**kwargs) -> Dict[str, str]:
        return {}

    store = StateStore(state_file=tmp_path / "state.json")
    engine = ModuleEngine(BuildingModelModule(renderer=_noop_renderer), store)
    engine.init()

    bad = _sample_2br_907sf_patch(tmp_path / "out")
    bad["walls_json"] = json.dumps(
        [{"id": "W1", "level_id": "NO_SUCH_LEVEL", "start": [0, 0], "end": [10, 0], "role": "exterior"}]
    )

    with pytest.raises(ValueError, match="unknown level_id"):
        engine.set(bad, source="doc_extracted")


def test_live_headless_aecviz_render_and_cli_flow(tmp_path: Path, capsys) -> None:
    """End-to-end integration test invoking @aeclib/aecviz headlessly and via aeckit CLI."""
    proj_dir = tmp_path / "cli_proj"
    proj_dir.mkdir()
    out_dir = proj_dir / "rendered"

    main(
        [
            "module",
            "building-model",
            "init",
            "--state",
            str(proj_dir),
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--json",
        ]
    )
    init_payload = json.loads(capsys.readouterr().out)
    assert init_payload["status"] == "NEEDS_INPUT"

    main(
        [
            "module",
            "building-model",
            "set",
            "--state",
            str(proj_dir),
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--patch",
            json.dumps(_sample_2br_907sf_patch(out_dir)),
            "--source",
            "doc_extracted",
            "--json",
        ]
    )
    review_payload = json.loads(capsys.readouterr().out)
    assert review_payload["status"] == "NEEDS_INPUT"
    assert review_payload["resolved"]["verification_viz_url"].startswith("https://aeclib.github.io/aecviz/#z=")

    main(
        [
            "module",
            "building-model",
            "set",
            "--state",
            str(proj_dir),
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--patch",
            '{"geometry_verified": true}',
            "--source",
            "user_confirmed",
            "--json",
        ]
    )
    done = json.loads(capsys.readouterr().out)
    assert done["status"] == "COMPLETE"

    svgs = done["outputs"]["artifacts"]["svgs"]
    assert set(svgs.keys()) == {"plan", "elev", "iso"}
    for view, svg_path_str in svgs.items():
        svg_path = Path(svg_path_str)
        assert svg_path.is_file(), f"Missing {view} SVG at {svg_path}"
        content = svg_path.read_text(encoding="utf-8")
        assert "<svg " in content and "</svg>" in content
