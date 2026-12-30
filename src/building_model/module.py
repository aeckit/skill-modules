from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from aeckit.runtime import (
    ComputeResult,
    FieldSpec,
    ProvenanceField,
    SkillModule,
    StepSpec,
    TraceEntry,
)

# Import zero-dependency aeclib_schema (with sibling repo fallback for local dev)
try:
    from aeclib_schema import (
        BUILDING_SCHEMA_VERSION,
        polygon_signed_area,
        validate_building_model,
    )
except ImportError:  # pragma: no cover - local sibling checkout fallback
    _here = Path(__file__).resolve()
    for _parent in _here.parents:
        _cand = _parent / "aeclib-org" / "schema" / "packages" / "py" / "src"
        if _cand.is_dir():
            sys.path.insert(0, str(_cand))
            break
    from aeclib_schema import (
        BUILDING_SCHEMA_VERSION,
        polygon_signed_area,
        validate_building_model,
    )

try:
    from building_model.viz import render_building_views
except ImportError:  # pragma: no cover - standalone --modules-dir fallback
    import importlib.util as _importlib_util

    _viz_spec = _importlib_util.spec_from_file_location("_building_model_viz", Path(__file__).parent / "viz.py")
    assert _viz_spec is not None and _viz_spec.loader is not None
    _viz_mod = _importlib_util.module_from_spec(_viz_spec)
    _viz_spec.loader.exec_module(_viz_mod)
    render_building_views = _viz_mod.render_building_views


SOURCE_KIND_CHOICES: List[str] = ["screenshot", "pdf_vector", "ifc", "manual", "preset"]
THEME_CHOICES: List[str] = ["light", "dark"]
CORNER_CHOICES: List[str] = ["SW", "SE", "NE", "NW"]
ELEVATION_DIR_CHOICES: List[str] = ["south", "north", "west", "east"]

VizRenderer = Callable[..., Dict[str, str]]


def _validate_json_object(raw: str) -> str:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Must be valid JSON object: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected a JSON object, got {type(parsed).__name__}.")
    return json.dumps(parsed)


def _validate_json_array(raw: str) -> str:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Must be valid JSON array: {exc}") from exc
    if not isinstance(parsed, list):
        raise ValueError(f"Expected a JSON array, got {type(parsed).__name__}.")
    return json.dumps(parsed)


def _validate_grids_json(raw: str) -> str:
    normalized = _validate_json_object(raw)
    parsed = json.loads(normalized)
    if "x" not in parsed or "y" not in parsed or not isinstance(parsed["x"], list) or not isinstance(parsed["y"], list):
        raise ValueError('grids_json must have list keys "x" and "y", e.g. {"x":[{"id":"A","pos":0}],"y":[{"id":"1","pos":0}]}.')
    return normalized


def _validate_levels_json(raw: str) -> str:
    normalized = _validate_json_array(raw)
    parsed = json.loads(normalized)
    if len(parsed) < 1:
        raise ValueError("levels_json must contain at least one level datum.")
    return normalized


def _validate_views_csv(raw: str) -> str:
    allowed = {"plan", "elev", "elevation", "iso", "isometric"}
    items = [v.strip().lower() for v in raw.split(",") if v.strip()]
    if not items:
        raise ValueError("render_views must list at least one view (plan, elev, iso).")
    bad = [v for v in items if v not in allowed]
    if bad:
        raise ValueError(f"Unsupported view(s): {', '.join(bad)}. Allowed: plan, elev, iso.")
    return ",".join(items)


class BuildingModelModule(SkillModule):
    """
    Staged geometry extraction & verification skill module producing a validated
    aeclib.building/v0 JSON model and headless @aeclib/viz-engine SVG views
    (Plan, Elevation, 3D Isometric) with zero local server required.
    """

    name = "building-model"
    version = "0.1.0"
    standard = BUILDING_SCHEMA_VERSION
    description = (
        "Extract, validate, and visualize minimal 3D building geometry (grids, levels, plates, "
        "walls, beams, columns) using aeclib/schema and headless @aeclib/viz-engine."
    )
    ssot_key = "building_model"
    skill_path = Path(__file__).parent / "SKILL.md"

    def __init__(self, renderer: Optional[VizRenderer] = None) -> None:
        self.renderer: VizRenderer = renderer if renderer is not None else render_building_views

    def fields(self) -> List[FieldSpec]:
        return [
            FieldSpec(
                name="title",
                field_type="string",
                prompt="Building / project title",
                ssot_paths=("project.title", "title"),
            ),
            FieldSpec(
                name="source_kind",
                field_type="enum",
                prompt="Geometry input source type",
                choices=SOURCE_KIND_CHOICES,
                default="screenshot",
            ),
            FieldSpec(
                name="source_image_path",
                field_type="string",
                prompt="Path to floor plan screenshot or PDF reference (optional notes if manual)",
                default="none",
            ),
            FieldSpec(
                name="notes",
                field_type="string",
                prompt="Engineering extraction notes or assumptions",
                default="Extracted minimal structural geometry",
            ),
            FieldSpec(
                name="grids_json",
                field_type="string",
                prompt='Gridlines JSON ({"x":[{"id":"A","pos":0},...],"y":[{"id":"1","pos":0},...]}) in decimal feet',
                validator=_validate_grids_json,
                ref=BUILDING_SCHEMA_VERSION,
            ),
            FieldSpec(
                name="levels_json",
                field_type="string",
                prompt='Levels JSON ([{"id":"L1","label":"Level 1","elevation":0},...]) ordered bottom to top in feet',
                validator=_validate_levels_json,
                ref=BUILDING_SCHEMA_VERSION,
            ),
            FieldSpec(
                name="plates_json",
                field_type="string",
                prompt='Floor/roof plates JSON ([{"id":"...","level_id":"...","kind":"floor|roof","polygon":[[x,y],...]}])',
                validator=_validate_json_array,
                ref=BUILDING_SCHEMA_VERSION,
            ),
            FieldSpec(
                name="walls_json",
                field_type="string",
                prompt='Wall lines JSON ([{"id":"...","level_id":"...","start":[x1,y1],"end":[x2,y2],"role":"exterior|interior"}])',
                validator=_validate_json_array,
                ref=BUILDING_SCHEMA_VERSION,
            ),
            FieldSpec(
                name="beams_json",
                field_type="string",
                prompt="Beams / girders / collectors JSON array (or [] if none)",
                default="[]",
                validator=_validate_json_array,
                ref=BUILDING_SCHEMA_VERSION,
            ),
            FieldSpec(
                name="columns_json",
                field_type="string",
                prompt="Columns / posts JSON array (or [] if none)",
                default="[]",
                validator=_validate_json_array,
                ref=BUILDING_SCHEMA_VERSION,
            ),
            FieldSpec(
                name="output_dir",
                field_type="string",
                prompt="Directory to save building_model.json and rendered SVG views",
                default=".runs/building-model",
            ),
            FieldSpec(
                name="render_views",
                field_type="string",
                prompt="Comma-separated views to render via @aeclib/viz-engine (plan,elev,iso)",
                default="plan,elev,iso",
                validator=_validate_views_csv,
            ),
            FieldSpec(
                name="render_theme",
                field_type="enum",
                prompt="SVG color theme",
                choices=THEME_CHOICES,
                default="light",
            ),
            FieldSpec(
                name="iso_corner",
                field_type="enum",
                prompt="3D isometric viewing corner",
                choices=CORNER_CHOICES,
                default="SW",
            ),
            FieldSpec(
                name="elevation_dir",
                field_type="enum",
                prompt="Elevation viewing side",
                choices=ELEVATION_DIR_CHOICES,
                default="south",
            ),
        ]

    def steps(self) -> List[StepSpec]:
        return [
            StepSpec(
                id="source_metadata",
                title="Project Title & Source Reference",
                inputs=["title", "source_kind", "source_image_path", "notes"],
            ),
            StepSpec(
                id="grids",
                title="Step 1: Structural Gridlines",
                inputs=["grids_json"],
                depends_on=["source_metadata"],
            ),
            StepSpec(
                id="levels_and_plates",
                title="Step 2: Story Levels & Floor/Roof Plates",
                inputs=["levels_json", "plates_json"],
                depends_on=["grids"],
            ),
            StepSpec(
                id="walls",
                title="Step 3: Structural Wall Lines",
                inputs=["walls_json"],
                depends_on=["levels_and_plates"],
            ),
            StepSpec(
                id="framing_members",
                title="Step 4: Beams & Columns",
                inputs=["beams_json", "columns_json"],
                depends_on=["walls"],
            ),
            StepSpec(
                id="render_options",
                title="Visualization Output Settings",
                inputs=["output_dir", "render_views", "render_theme", "iso_corner", "elevation_dir"],
                depends_on=["framing_members"],
            ),
            StepSpec(
                id="validate_and_render",
                title="Validate Schema & Render @aeclib/viz-engine SVGs",
                compute=self._compute_and_render,
            ),
        ]

    def _compute_and_render(self, state: Dict[str, Any]) -> ComputeResult:
        notes_parts: List[str] = []
        if state.get("notes"):
            notes_parts.append(str(state["notes"]))
        if state.get("source_image_path") and str(state["source_image_path"]).lower() != "none":
            notes_parts.append(f"Source file: {state['source_image_path']}")

        model_dict: Dict[str, Any] = {
            "schema": BUILDING_SCHEMA_VERSION,
            "units": "ft",
            "metadata": {
                "title": str(state["title"]),
                "source": str(state["source_kind"]),
                "notes": " | ".join(notes_parts),
            },
            "levels": json.loads(state["levels_json"]),
            "grids": json.loads(state["grids_json"]),
            "plates": json.loads(state["plates_json"]),
            "walls": json.loads(state["walls_json"]),
            "beams": json.loads(state["beams_json"]),
            "columns": json.loads(state["columns_json"]),
        }

        validation = validate_building_model(model_dict)
        if not validation.valid or validation.model is None:
            error_msgs = "; ".join(
                f"{issue.path}: {issue.message}" for issue in validation.issues if issue.severity == "error"
            )
            raise ValueError(f"BuildingModel validation failed ({BUILDING_SCHEMA_VERSION}): {error_msgs}")

        model = validation.model
        canonical_dict = model.to_dict()

        out_dir = Path(str(state["output_dir"])).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        model_json_path = out_dir / "building_model.json"
        model_json_path.write_text(json.dumps(canonical_dict, indent=2) + "\n", encoding="utf-8")

        views: Sequence[str] = [v.strip() for v in str(state["render_views"]).split(",") if v.strip()]
        rendered_svgs = self.renderer(
            model_json_path=model_json_path,
            output_dir=out_dir,
            views=views,
            theme=str(state["render_theme"]),
            corner=str(state["iso_corner"]),
            elevation_dir=str(state["elevation_dir"]),
        )

        total_floor_sf = round(
            sum(abs(polygon_signed_area(p.polygon)) for p in model.plates if p.kind == "floor"), 2
        )
        total_roof_sf = round(
            sum(abs(polygon_signed_area(p.polygon)) for p in model.plates if p.kind in ("roof", "canopy")), 2
        )
        max_elev = max(lvl.elevation for lvl in model.levels)
        warnings = [
            {"code": i.code, "path": i.path, "message": i.message}
            for i in validation.issues
            if i.severity == "warning"
        ]

        summary = {
            "x_grid_count": len(model.grids.x),
            "y_grid_count": len(model.grids.y),
            "level_count": len(model.levels),
            "max_level_elevation_ft": max_elev,
            "plate_count": len(model.plates),
            "floor_area_sf": total_floor_sf,
            "roof_area_sf": total_roof_sf,
            "wall_count": len(model.walls),
            "beam_count": len(model.beams),
            "column_count": len(model.columns),
        }

        outputs: Dict[str, Any] = {
            "schema": BUILDING_SCHEMA_VERSION,
            "model": canonical_dict,
            "summary": summary,
            "warnings": warnings,
            "artifacts": {
                "model_json": str(model_json_path),
                "svgs": rendered_svgs,
            },
        }

        derived_fields: Dict[str, ProvenanceField] = {
            "model_json_path": ProvenanceField(str(model_json_path), "derived", ref=BUILDING_SCHEMA_VERSION),
            "floor_area_sf": ProvenanceField(total_floor_sf, "derived", ref="aeclib_schema.polygon_signed_area"),
            "roof_area_sf": ProvenanceField(total_roof_sf, "derived", ref="aeclib_schema.polygon_signed_area"),
        }

        trace_entries: List[TraceEntry] = [
            TraceEntry(
                step="validate_and_render",
                parameter="schema_validation",
                value="PASSED",
                code_ref=BUILDING_SCHEMA_VERSION,
                note=f"{len(model.grids.x)}x{len(model.grids.y)} grids, {len(model.plates)} plates, {len(model.walls)} walls, {len(model.beams)} beams, {len(model.columns)} columns",
            ),
            TraceEntry(
                step="validate_and_render",
                parameter="model_json",
                value=str(model_json_path),
                code_ref="aeclib_schema.BuildingModel.to_dict",
            ),
            TraceEntry(
                step="validate_and_render",
                parameter="rendered_svgs",
                value=rendered_svgs,
                code_ref="@aeclib/viz-engine",
                note="Rendered headlessly via @aeclib/viz-engine CLI (no local server required)",
            ),
        ]

        return ComputeResult(outputs=outputs, fields=derived_fields, trace=trace_entries)
