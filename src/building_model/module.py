from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from aeckit.runtime import (
    ComputeResult,
    FieldSpec,
    ProvenanceField,
    ResolverResult,
    SectionSpec,
    SkillModule,
    StepSpec,
    TraceEntry,
)

# Import zero-dependency aeclib_schema (with sibling repo fallback for local dev)
try:
    from aeclib_schema import (
        BUILDING_SCHEMA_VERSION,
        BuildingModel,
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
        BuildingModel,
        validate_building_model,
    )

try:
    from building_model.helpers import (
        DEFAULT_AECVIZ_BASE_URL,
        MAX_URL_HASH_CHARS,
        analyze_building_model,
        build_verification_viz_url,
        compute_model_sha256,
    )
    from building_model.viz import render_building_views
except ImportError:  # pragma: no cover - standalone --modules-dir fallback
    import importlib.util as _importlib_util

    _helpers_spec = _importlib_util.spec_from_file_location("_building_model_helpers", Path(__file__).parent / "helpers.py")
    assert _helpers_spec is not None and _helpers_spec.loader is not None
    _helpers_mod = _importlib_util.module_from_spec(_helpers_spec)
    _helpers_spec.loader.exec_module(_helpers_mod)
    DEFAULT_AECVIZ_BASE_URL = _helpers_mod.DEFAULT_AECVIZ_BASE_URL
    MAX_URL_HASH_CHARS = _helpers_mod.MAX_URL_HASH_CHARS
    analyze_building_model = _helpers_mod.analyze_building_model
    build_verification_viz_url = _helpers_mod.build_verification_viz_url
    compute_model_sha256 = _helpers_mod.compute_model_sha256

    _viz_spec = _importlib_util.spec_from_file_location("_building_model_viz", Path(__file__).parent / "viz.py")
    assert _viz_spec is not None and _viz_spec.loader is not None
    _viz_mod = _importlib_util.module_from_spec(_viz_spec)
    _viz_spec.loader.exec_module(_viz_mod)
    render_building_views = _viz_mod.render_building_views


INPUT_MODE_CHOICES: List[str] = ["file", "inline"]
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
        raise ValueError(
            'grids_json must have list keys "x" and "y", e.g. {"x":[{"id":"A","pos":0}],"y":[{"id":"1","pos":0}]}.'
        )
    return normalized


def _validate_levels_json(raw: str) -> str:
    normalized = _validate_json_array(raw)
    parsed = json.loads(normalized)
    if len(parsed) < 1:
        raise ValueError("levels_json must contain at least one level datum.")
    return normalized


def _validate_views_csv(raw: str) -> str:
    cleaned = raw.strip().lower()
    if cleaned == "none":
        return "none"
    allowed = {"plan", "elev", "elevation", "iso", "isometric"}
    items = [v.strip().lower() for v in raw.split(",") if v.strip()]
    if not items:
        raise ValueError("render_views must list at least one view (plan, elev, iso) or 'none'.")
    bad = [v for v in items if v not in allowed]
    if bad:
        raise ValueError(f"Unsupported view(s): {', '.join(bad)}. Allowed: plan, elev, iso, or none.")
    return ",".join(items)


def _load_and_validate_model_file(model_path_str: str) -> Tuple[Path, Dict[str, Any], BuildingModel, List[Dict[str, Any]]]:
    """Load a standalone BuildingModel JSON from disk and enforce strict aeclib-schema validation."""
    path = Path(model_path_str).expanduser()
    if not path.exists():
        raise ValueError(f"Building model file not found: '{model_path_str}'.")
    if not path.is_file():
        raise ValueError(f"Building model path is not a file: '{model_path_str}'.")
    if path.name == "building.json" and (path.parent / "project.json").exists():
        raise ValueError(
            "Do not name the standalone geometry file 'building.json' next to 'project.json': "
            "aeckit-cli treats 'building.json' as a legacy project SSoT alias and would overwrite it. "
            "Name the geometry file 'building_model.json' instead."
        )

    try:
        raw_data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in '{model_path_str}': {exc}") from exc

    validation = validate_building_model(raw_data)
    errors = [i for i in validation.issues if i.severity == "error"]
    warnings = [
        {"code": i.code, "severity": "warning", "path": i.path, "message": i.message}
        for i in validation.issues
        if i.severity == "warning"
    ]
    if not validation.valid or validation.model is None or errors:
        error_msgs = "; ".join(f"[{e.code}] {e.path or 'root'}: {e.message}" for e in errors)
        raise ValueError(f"BuildingModel validation failed ({BUILDING_SCHEMA_VERSION}): {error_msgs}")

    return path.resolve(), validation.model.to_dict(), validation.model, warnings


def _validate_model_path_field(raw: str) -> str:
    _load_and_validate_model_file(raw)
    return raw


def _validate_geometry_verified(raw: bool) -> bool:
    if raw is not True:
        raise ValueError(
            "geometry_verified must be true to finalize. If adjustments are needed, edit "
            "building_model.json (or download edits from aecviz), re-submit model_path (or updated "
            "geometry fields) to re-validate, and confirm geometry_verified=true once verified."
        )
    return True


class BuildingModelModule(SkillModule):
    """
    Staged building geometry extraction, validation, and verification skill module targeting
    the open aeclib.building/v0 schema and @aeclib/aecviz.

    Supports both:
    - File-backed geometry (`input_mode="file"`, `model_path` pointing to standalone
      `building_model.json` next to `project.json`), and
    - Staged inline JSON (`input_mode="inline"`, `grids_json`, `levels_json`, `plates_json`,
      `walls_json`, `beams_json`, `columns_json`).

    Deterministically validates with `aeclib-schema`, runs engineering sanity advisories
    (area reconciliation, roof pitch vs. wall height, grid snap drift), generates a client-side
    compressed `aecviz` verification URL (`https://aeclib.github.io/aecviz/#z=...`), optionally
    renders headless SVGs when local `@aeclib/aecviz` CLI is present, and requires explicit
    engineer sign-off (`geometry_verified=true`) guarded by a content SHA-256 hash.
    """

    name = "building-model"
    version = "0.2.0"
    standard = BUILDING_SCHEMA_VERSION
    description = (
        "Extract, validate, and visually verify minimal 3D building geometry (aeclib.building/v0) "
        "into standalone building_model.json with aecviz deep-link review and optional headless SVGs."
    )
    ssot_key = "building_model"
    skill_path = Path(__file__).parent / "SKILL.md"

    def __init__(
        self,
        renderer: Optional[VizRenderer] = None,
        aecviz_base_url: str = DEFAULT_AECVIZ_BASE_URL,
        max_url_hash_chars: int = MAX_URL_HASH_CHARS,
    ) -> None:
        self._explicit_renderer: bool = renderer is not None
        self.renderer: VizRenderer = renderer if renderer is not None else render_building_views
        self._aecviz_base_url = aecviz_base_url
        self._max_url_hash_chars = max_url_hash_chars

    def sections(self) -> List[SectionSpec]:
        return [
            SectionSpec(
                id="source",
                title="Drawing Source & Reference",
                summary="Capture title, input mode, drawing provenance, and optional architectural area for cross-checking.",
                defines=("title", "input_mode", "source_kind", "source_image_path", "reference_area_sf"),
            ),
            SectionSpec(
                id="geometry",
                title="Geometry Extraction",
                summary="Provide standalone building_model.json (file mode) or staged inline JSON arrays (inline mode).",
                defines=("model_path", "grids_json", "levels_json", "plates_json", "walls_json", "beams_json", "columns_json"),
            ),
            SectionSpec(
                id="render",
                title="Validation & Visualization",
                summary="Validate via aeclib-schema, run sanity checks, generate aecviz #z= URL, and render optional SVGs.",
                defines=("output_dir", "render_views", "model_sha256", "verification_viz_url"),
            ),
            SectionSpec(
                id="verification",
                title="Engineer Visual Review & Sign-Off",
                summary="Review geometry in aecviz (or rendered SVGs) and confirm before locking summary into project.json.",
                defines=("geometry_verified", "building_model"),
            ),
        ]

    def fields(self) -> List[FieldSpec]:
        return [
            FieldSpec(
                name="title",
                field_type="string",
                prompt="Building / project title",
                ssot_paths=("name", "project.title", "title"),
            ),
            FieldSpec(
                name="input_mode",
                field_type="enum",
                prompt="Provide geometry as a standalone file ('file') or inline JSON fields ('inline')?",
                choices=INPUT_MODE_CHOICES,
                default="inline",
                help_text="'file' reads an existing building_model.json; 'inline' builds it from staged JSON fields.",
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
                prompt="Path or sheet reference for floor plan screenshot / PDF",
                default="none",
            ),
            FieldSpec(
                name="notes",
                field_type="string",
                prompt="Engineering extraction notes or assumptions",
                default="Extracted minimal structural geometry",
            ),
            FieldSpec(
                name="has_reference_area",
                field_type="bool",
                prompt="Do the drawings state a reference gross floor/footprint area (SF) to cross-check?",
                default=False,
                help_text="When true, unlocks reference_area_sf to flag >5% area discrepancies.",
            ),
            FieldSpec(
                name="reference_area_sf",
                field_type="float",
                prompt="Reference architectural area from the drawings",
                exclusive_min=0.0,
                unit="sf",
                ssot_paths=("floor_area_sf",),
                help_text="Gross floor or footprint area from the architectural building data table.",
            ),
            # File mode input
            FieldSpec(
                name="model_path",
                field_type="string",
                prompt="Path to standalone building_model.json (aeclib.building/v0, placed next to project.json)",
                validator=_validate_model_path_field,
                ref=BUILDING_SCHEMA_VERSION,
                help_text="Must exist on disk and pass strict aeclib-schema validation.",
            ),
            # Inline mode inputs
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
            # Render options
            FieldSpec(
                name="output_dir",
                field_type="string",
                prompt="Directory to save building_model.json (inline mode) and optional rendered SVG views",
                default=".runs/building-model",
            ),
            FieldSpec(
                name="render_views",
                field_type="string",
                prompt="Comma-separated headless SVG views to render via @aeclib/aecviz (plan,elev,iso or none)",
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
            # Derived verification fields
            FieldSpec(
                name="model_json_path",
                field_type="string",
                prompt="Resolved path to canonical building_model.json",
                ref=BUILDING_SCHEMA_VERSION,
            ),
            FieldSpec(
                name="model_sha256",
                field_type="string",
                prompt="Canonical SHA-256 digest of validated building_model.json",
                ref="deterministic integrity hash",
            ),
            FieldSpec(
                name="verification_viz_url",
                field_type="string",
                prompt="Client-side deployed aecviz URL for interactive 3D/Plan/Elevation review",
                ref=DEFAULT_AECVIZ_BASE_URL,
            ),
            # Human sign-off gate
            FieldSpec(
                name="geometry_verified",
                field_type="bool",
                prompt="Has the engineer visually reviewed and verified building_model.json in aecviz?",
                validator=_validate_geometry_verified,
                help_text="Confirm true only after the engineer verifies the extracted geometry.",
            ),
        ]

    def steps(self) -> List[StepSpec]:
        is_file_mode = lambda v: str(v.get("input_mode", "inline")) == "file"
        is_inline_mode = lambda v: str(v.get("input_mode", "inline")) != "file"

        return [
            StepSpec(
                id="source_metadata",
                title="Project Title & Source Reference",
                section="source",
                inputs=("title", "input_mode", "source_kind", "source_image_path", "has_reference_area"),
            ),
            StepSpec(
                id="reference_area",
                title="Reference Architectural Area",
                section="source",
                depends_on=("source_metadata",),
                skip_if=lambda v: not bool(v.get("has_reference_area", False)),
                inputs=("reference_area_sf",),
            ),
            StepSpec(
                id="inline_notes",
                title="Extraction Notes & Assumptions",
                section="source",
                depends_on=("source_metadata",),
                skip_if=is_file_mode,
                inputs=("notes",),
            ),
            # File mode branch
            StepSpec(
                id="model_file",
                title="Standalone Building Model File",
                section="geometry",
                depends_on=("source_metadata", "reference_area"),
                skip_if=is_inline_mode,
                inputs=("model_path",),
            ),
            # Inline mode branch
            StepSpec(
                id="grids",
                title="Step 1: Structural Gridlines",
                section="geometry",
                depends_on=("source_metadata", "reference_area", "inline_notes"),
                skip_if=is_file_mode,
                inputs=("grids_json",),
            ),
            StepSpec(
                id="levels_and_plates",
                title="Step 2: Story Levels & Floor/Roof Plates",
                section="geometry",
                depends_on=("grids",),
                skip_if=is_file_mode,
                inputs=("levels_json", "plates_json"),
            ),
            StepSpec(
                id="walls",
                title="Step 3: Structural Wall Lines",
                section="geometry",
                depends_on=("levels_and_plates",),
                skip_if=is_file_mode,
                inputs=("walls_json",),
            ),
            StepSpec(
                id="framing_members",
                title="Step 4: Beams & Columns",
                section="geometry",
                depends_on=("walls",),
                skip_if=is_file_mode,
                inputs=("beams_json", "columns_json"),
            ),
            StepSpec(
                id="render_options",
                title="Validate Schema, Build aecviz Link & Render SVGs",
                section="render",
                depends_on=("model_file", "framing_members"),
                inputs=("output_dir", "render_views", "render_theme", "iso_corner", "elevation_dir"),
                resolver=self._resolve_validate_and_render,
            ),
            StepSpec(
                id="human_verification",
                title="Engineer Visual Verification in aecviz",
                section="verification",
                depends_on=("render_options",),
                inputs=("geometry_verified",),
                compute=self._compute_verified_output,
            ),
        ]

    def _assemble_or_load_model(
        self, state: Dict[str, Any]
    ) -> Tuple[Path, Dict[str, Any], BuildingModel, List[Dict[str, Any]]]:
        mode = str(state.get("input_mode", "inline"))
        if mode == "file":
            return _load_and_validate_model_file(str(state["model_path"]))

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
        errors = [i for i in validation.issues if i.severity == "error"]
        warnings = [
            {"code": i.code, "severity": "warning", "path": i.path, "message": i.message}
            for i in validation.issues
            if i.severity == "warning"
        ]
        if not validation.valid or validation.model is None or errors:
            error_msgs = "; ".join(f"{e.path or 'root'}: {e.message}" for e in errors)
            raise ValueError(f"BuildingModel validation failed ({BUILDING_SCHEMA_VERSION}): {error_msgs}")

        model = validation.model
        canonical_dict = model.to_dict()

        out_dir = Path(str(state["output_dir"])).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        model_json_path = out_dir / "building_model.json"
        model_json_path.write_text(json.dumps(canonical_dict, indent=2) + "\n", encoding="utf-8")

        return model_json_path, canonical_dict, model, warnings

    def _render_svgs_safely(
        self,
        model_json_path: Path,
        state: Dict[str, Any],
    ) -> Tuple[Dict[str, str], Optional[Dict[str, Any]]]:
        raw_views = str(state.get("render_views", "plan,elev,iso")).strip().lower()
        if raw_views == "none":
            return {}, None

        views: Sequence[str] = [v.strip() for v in raw_views.split(",") if v.strip()]
        out_dir = Path(str(state["output_dir"])).expanduser().resolve()
        try:
            rendered = self.renderer(
                model_json_path=model_json_path,
                output_dir=out_dir,
                views=views,
                theme=str(state["render_theme"]),
                corner=str(state["iso_corner"]),
                elevation_dir=str(state["elevation_dir"]),
            )
            return rendered, None
        except FileNotFoundError as exc:
            if self._explicit_renderer:
                raise
            return {}, {
                "code": "headless_aecviz_unavailable",
                "severity": "info",
                "message": (
                    f"Local headless @aeclib/aecviz CLI not found ({exc}); skipped local SVG rendering. "
                    "Use verification_viz_url in your browser to inspect and verify."
                ),
            }

    def _resolve_validate_and_render(self, state: Dict[str, Any]) -> ResolverResult:
        model_json_path, canonical_dict, model, schema_warnings = self._assemble_or_load_model(state)

        model_sha256 = compute_model_sha256(canonical_dict)
        viz_url, embedded = build_verification_viz_url(
            canonical_dict,
            base_url=self._aecviz_base_url,
            max_hash_chars=self._max_url_hash_chars,
        )

        rendered_svgs, render_advisory = self._render_svgs_safely(model_json_path, state)

        ref_area = state.get("reference_area_sf") if state.get("has_reference_area") else None
        analysis = analyze_building_model(model, reference_area_sf=ref_area)
        summary = analysis["summary"]
        advisories: List[Dict[str, Any]] = list(analysis["advisories"]) + list(schema_warnings)
        if render_advisory is not None:
            advisories.append(render_advisory)
        if not embedded:
            advisories.append(
                {
                    "code": "viz_url_payload_too_large",
                    "severity": "info",
                    "message": (
                        f"Compressed model exceeded {self._max_url_hash_chars} URL hash characters; "
                        f"open {self._aecviz_base_url} and drag-and-drop '{model_json_path.name}' directly."
                    ),
                }
            )

        derived_fields: Dict[str, ProvenanceField] = {
            "model_json_path": ProvenanceField(str(model_json_path), "derived", ref=BUILDING_SCHEMA_VERSION),
            "model_sha256": ProvenanceField(
                model_sha256,
                "derived",
                ref=BUILDING_SCHEMA_VERSION,
                notes="Canonical minified JSON SHA-256 digest.",
            ),
            "verification_viz_url": ProvenanceField(
                viz_url,
                "derived",
                ref=self._aecviz_base_url,
                notes=(
                    "Client-side #z= compressed URL hash (never sent to server)."
                    if embedded
                    else "Payload exceeded hash budget; open URL and drop building_model.json."
                ),
            ),
            "floor_area_sf": ProvenanceField(summary["floor_area_sf"], "derived", ref="aeclib_schema.polygon_signed_area"),
            "roof_area_sf": ProvenanceField(summary["roof_area_sf"], "derived", ref="aeclib_schema.polygon_signed_area"),
        }

        bbox = summary["bounding_box_ft"]
        trace_entries: List[TraceEntry] = [
            TraceEntry(
                step="render_options",
                parameter="schema_validation",
                value="PASSED",
                code_ref=BUILDING_SCHEMA_VERSION,
                note=(
                    f"{summary['x_grid_count']}x{summary['y_grid_count']} grids, {summary['level_count']} levels, "
                    f"{summary['plate_count']} plates, {summary['wall_count']} walls, "
                    f"{summary['beam_count']} beams, {summary['column_count']} columns"
                ),
            ),
            TraceEntry(
                step="render_options",
                parameter="bounding_box_ft",
                value=f"{bbox['length_x']} x {bbox['width_y']} x {bbox['max_height_z']}",
                unit="ft",
                source="derived",
                note="Overall L_x x W_y x H_z bounding box.",
            ),
            TraceEntry(
                step="render_options",
                parameter="model_json",
                value=str(model_json_path),
                code_ref="aeclib_schema.BuildingModel.to_dict",
            ),
            TraceEntry(
                step="render_options",
                parameter="model_sha256",
                value=model_sha256,
                source="derived",
            ),
            TraceEntry(
                step="render_options",
                parameter="verification_viz_url",
                value=viz_url,
                code_ref=self._aecviz_base_url,
                note="Client-side aecviz deep-link." if embedded else "Fallback bare aecviz URL.",
            ),
            TraceEntry(
                step="render_options",
                parameter="rendered_svgs",
                value=rendered_svgs,
                code_ref="@aeclib/aecviz",
                note="Headless SVG views rendered via @aeclib/aecviz CLI." if rendered_svgs else "Skipped local SVG render.",
            ),
        ]
        for adv in advisories:
            trace_entries.append(
                TraceEntry(
                    step="render_options",
                    parameter=f"advisory:{adv['code']}",
                    value=adv["severity"],
                    source="derived",
                    note=adv["message"],
                )
            )

        return ResolverResult(fields=derived_fields, trace=trace_entries)

    def _compute_verified_output(self, state: Dict[str, Any]) -> ComputeResult:
        model_json_path_str = str(state["model_json_path"])
        model_json_path, canonical_dict, model, schema_warnings = _load_and_validate_model_file(model_json_path_str)

        current_sha256 = compute_model_sha256(canonical_dict)
        validated_sha256 = state.get("model_sha256")
        if validated_sha256 and current_sha256 != validated_sha256:
            raise ValueError(
                f"Stale verification detected: '{model_json_path}' changed on disk since last validation "
                f"(validated={validated_sha256[:12]}, current={current_sha256[:12]}). "
                "Re-submit model_path (or updated geometry fields) via `aeckit module building-model set` "
                "to re-validate and refresh verification_viz_url before confirming geometry_verified=true."
            )

        viz_url, embedded = build_verification_viz_url(
            canonical_dict,
            base_url=self._aecviz_base_url,
            max_hash_chars=self._max_url_hash_chars,
        )
        rendered_svgs, render_advisory = self._render_svgs_safely(model_json_path, state)

        ref_area = state.get("reference_area_sf") if state.get("has_reference_area") else None
        analysis = analyze_building_model(model, reference_area_sf=ref_area)
        advisories: List[Dict[str, Any]] = list(analysis["advisories"]) + list(schema_warnings)
        if render_advisory is not None:
            advisories.append(render_advisory)
        if not embedded:
            advisories.append(
                {
                    "code": "viz_url_payload_too_large",
                    "severity": "info",
                    "message": (
                        f"Compressed model exceeded {self._max_url_hash_chars} URL hash characters; "
                        f"open {self._aecviz_base_url} and drag-and-drop '{model_json_path.name}' directly."
                    ),
                }
            )

        outputs: Dict[str, Any] = {
            "schema": BUILDING_SCHEMA_VERSION,
            "units": model.units,
            "model_path": model_json_path.name,
            "model_sha256": current_sha256,
            "verified": True,
            "input_mode": str(state.get("input_mode", "inline")),
            "source_kind": str(state["source_kind"]),
            "source_image_path": str(state["source_image_path"]),
            "reference_area_sf": ref_area,
            "verification_viz_url": viz_url,
            "summary": analysis["summary"],
            "advisories": advisories,
            "artifacts": {
                "model_json": str(model_json_path),
                "svgs": rendered_svgs,
            },
        }
        if model.metadata is not None:
            meta_dict = model.metadata.to_dict()
            if meta_dict:
                outputs["metadata"] = meta_dict

        trace_entries = [
            TraceEntry(
                step="human_verification",
                parameter="geometry_verified",
                value=True,
                code_ref=BUILDING_SCHEMA_VERSION,
                source="user_confirmed",
                note=f"Verified '{model_json_path.name}' (sha256={current_sha256[:12]}).",
            )
        ]

        return ComputeResult(outputs=outputs, trace=trace_entries)
