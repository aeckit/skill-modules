from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Sequence

import pytest

from aeckit.runtime import ModuleEngine, StateStore
from building_model import BuildingModelModule


def _sample_2br_907sf_patch(output_dir: Path) -> Dict[str, str]:
    """Minimal structural geometry extracted from the 22' x 40' 2-Bedroom (907 SF) floor plan."""
    grids = {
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
    }
    levels = [
        {"id": "L1", "label": "Level 1", "elevation": 0.0},
        {"id": "ROOF", "label": "Roof Eave", "elevation": 9.0},
    ]
    plates = [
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
    ]
    walls = [
        # Exterior perimeter
        {"id": "W_3_west", "level_id": "L1", "start": [0.0, 0.0], "end": [0.0, 40.0], "grid_ref": "3", "role": "exterior", "structural_role": "both"},
        {"id": "W_1_east", "level_id": "L1", "start": [22.0, 0.0], "end": [22.0, 40.0], "grid_ref": "1", "role": "exterior", "structural_role": "both"},
        {"id": "W_C_south", "level_id": "L1", "start": [0.0, 0.0], "end": [22.0, 0.0], "grid_ref": "C", "role": "exterior", "structural_role": "shear"},
        {"id": "W_A_north", "level_id": "L1", "start": [0.0, 40.0], "end": [22.0, 40.0], "grid_ref": "A", "role": "exterior", "structural_role": "shear"},
        # Interior Grid 2 spine (discontinuous across Kitchen/Living open bay)
        {"id": "W_2_south", "level_id": "L1", "start": [11.0, 0.0], "end": [11.0, 12.5], "grid_ref": "2", "role": "interior", "structural_role": "both"},
        {"id": "W_2_north", "level_id": "L1", "start": [11.0, 27.5], "end": [11.0, 40.0], "grid_ref": "2", "role": "interior", "structural_role": "both"},
        # Interior bedroom/bath partitions
        {"id": "W_B_bed_s", "level_id": "L1", "start": [11.0, 10.0], "end": [22.0, 10.0], "grid_ref": "B", "role": "interior", "structural_role": "partition"},
        {"id": "W_bed_n", "level_id": "L1", "start": [11.0, 30.0], "end": [22.0, 30.0], "role": "interior", "structural_role": "partition"},
        {"id": "W_bath_n", "level_id": "L1", "start": [0.0, 8.0], "end": [6.0, 8.0], "role": "interior", "structural_role": "partition"},
    ]
    beams = [
        {"id": "B_2_living", "level_id": "ROOF", "start": [11.0, 12.5], "end": [11.0, 27.5], "grid_ref": "2", "role": "gravity"},
    ]
    columns = [
        {"id": "C_2S", "level_id": "L1", "pos": [11.0, 12.5]},
        {"id": "C_2N", "level_id": "L1", "pos": [11.0, 27.5]},
    ]
    return {
        "title": "2 Bedroom Unit (907 SF)",
        "source_kind": "screenshot",
        "source_image_path": "2br-907sf-plan.jpg",
        "notes": "22x40 grid box; assumed 9 ft plate height and 4:12 gable roof with girder along Grid 2.",
        "grids_json": json.dumps(grids),
        "levels_json": json.dumps(levels),
        "plates_json": json.dumps(plates),
        "walls_json": json.dumps(walls),
        "beams_json": json.dumps(beams),
        "columns_json": json.dumps(columns),
        "output_dir": str(output_dir),
        "render_views": "plan,elev,iso",
        "render_theme": "light",
        "iso_corner": "SW",
        "elevation_dir": "south",
    }


def test_staged_gating_and_stub_render(tmp_path: Path) -> None:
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
    done = engine.set(_sample_2br_907sf_patch(out_dir), source="doc_extracted")
    assert done["status"] == "COMPLETE"
    assert done["outputs"]["schema"] == "aeclib.building/v0"
    assert done["outputs"]["summary"]["floor_area_sf"] == pytest.approx(880.0)
    assert done["outputs"]["summary"]["wall_count"] == 9
    assert done["outputs"]["summary"]["beam_count"] == 1
    assert done["outputs"]["summary"]["column_count"] == 2
    assert len(calls) == 1
    assert (out_dir / "building_model.json").is_file()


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


def test_live_headless_viz_engine_render(tmp_path: Path) -> None:
    """End-to-end integration test invoking @aeclib/viz-engine headlessly (no server)."""
    store = StateStore(state_file=tmp_path / "state.json")
    engine = ModuleEngine(BuildingModelModule(), store)
    engine.init()

    out_dir = tmp_path / "rendered"
    done = engine.set(_sample_2br_907sf_patch(out_dir), source="doc_extracted")
    assert done["status"] == "COMPLETE"

    svgs = done["outputs"]["artifacts"]["svgs"]
    assert set(svgs.keys()) == {"plan", "elev", "iso"}
    for view, svg_path_str in svgs.items():
        svg_path = Path(svg_path_str)
        assert svg_path.is_file(), f"Missing {view} SVG at {svg_path}"
        content = svg_path.read_text(encoding="utf-8")
        assert "<svg " in content and "</svg>" in content
