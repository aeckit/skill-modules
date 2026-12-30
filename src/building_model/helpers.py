"""Deterministic geometry helpers, engineering sanity checks, and aecviz URL encoding."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import zlib
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse

from aeclib_schema.building.models import BuildingModel, Plate, Wall
from aeclib_schema.building.validate import polygon_signed_area

DEFAULT_AECVIZ_BASE_URL: str = "https://aeclib.github.io/aecviz/"
MAX_URL_HASH_CHARS: int = 16_000
DEFAULT_AREA_TOLERANCE_RATIO: float = 0.05
DEFAULT_SNAP_TOLERANCE_FT: float = 0.25
DEFAULT_PITCH_ELEV_TOLERANCE_FT: float = 0.35

_EPS = 1e-6

_FT_IN_PATTERN = re.compile(
    r"""
    ^\s*
    (?P<sign>[+-])?\s*
    (?:
        (?P<feet>\d+(?:\.\d+)?)\s*(?:'|ft|feet)
        (?:
            [\s-]+
            (?P<inches>\d+(?:\.\d+)?)
            (?:\s+(?P<num>\d+)\s*/\s*(?P<den>\d+))?
            \s*(?:"|in|inch|inches)?
        )?
      |
        (?P<only_inches>\d+(?:\.\d+)?)
        (?:\s+(?P<only_num>\d+)\s*/\s*(?P<only_den>\d+))?
        \s*(?:"|in|inch|inches)
      |
        (?P<plain_ft>\d+(?:\.\d+)?)
    )
    \s*$
    """,
    re.VERBOSE | re.IGNORECASE,
)


def parse_architectural_length(text: str, precision: int = 4) -> float:
    """
    Deterministically convert an architectural length string to decimal feet.

    Examples:
        "12'-9\""       -> 12.75
        "37'-4\""       -> 37.3333
        "9'-8 1/2\""    -> 9.7083
        "18\""          -> 1.5
        "10.5'"         -> 10.5
        "29.0"          -> 29.0
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Architectural length must be a non-empty string.")

    cleaned = text.strip().replace("\u2032", "'").replace("\u2033", '"').replace("\u2019", "'").replace("\u201d", '"')
    match = _FT_IN_PATTERN.match(cleaned)
    if not match:
        raise ValueError(f"Could not parse architectural length '{text}'.")

    sign = -1.0 if match.group("sign") == "-" else 1.0

    if match.group("plain_ft") is not None:
        feet_val = float(match.group("plain_ft"))
    elif match.group("only_inches") is not None:
        inches = float(match.group("only_inches"))
        if match.group("only_num") is not None:
            den = float(match.group("only_den"))
            if den <= 0:
                raise ValueError(f"Invalid fraction denominator in '{text}'.")
            inches += float(match.group("only_num")) / den
        feet_val = inches / 12.0
    else:
        feet_val = float(match.group("feet"))
        if match.group("inches") is not None:
            inches = float(match.group("inches"))
            if match.group("num") is not None:
                den = float(match.group("den"))
                if den <= 0:
                    raise ValueError(f"Invalid fraction denominator in '{text}'.")
                inches += float(match.group("num")) / den
            feet_val += inches / 12.0

    return round(sign * feet_val, precision)


def canonical_model_json_bytes(model_dict: Dict[str, Any]) -> bytes:
    """Serialize a BuildingModel dict to deterministic compact UTF-8 JSON bytes."""
    return json.dumps(model_dict, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")


def compute_model_sha256(model_dict: Dict[str, Any]) -> str:
    """Compute a content-addressed SHA-256 hex digest for a BuildingModel dict."""
    return hashlib.sha256(canonical_model_json_bytes(model_dict)).hexdigest()


def build_verification_viz_url(
    model_dict: Dict[str, Any],
    base_url: str = DEFAULT_AECVIZ_BASE_URL,
    max_hash_chars: int = MAX_URL_HASH_CHARS,
) -> Tuple[str, bool]:
    """
    Build a client-side compressed verification URL for the deployed aecviz app:
        https://aeclib.github.io/aecviz/#z=<base64url(deflate-raw(minified-json))>

    Returns (url, embedded_in_url). If the encoded payload exceeds max_hash_chars,
    falls back to the bare base_url with embedded_in_url=False so the user can open
    or drag-and-drop building_model.json directly.
    """
    minified = json.dumps(model_dict, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    compressor = zlib.compressobj(level=9, wbits=-15)
    compressed = compressor.compress(minified) + compressor.flush()
    encoded = base64.urlsafe_b64encode(compressed).rstrip(b"=").decode("ascii")

    clean_base = base_url.split("#", 1)[0]
    if len(encoded) > max_hash_chars:
        return clean_base, False
    return f"{clean_base}#z={encoded}", True


def decode_verification_viz_hash(url_or_hash: str) -> Dict[str, Any]:
    """Decode an aecviz `#z=<base64url(deflate-raw)>` URL or hash fragment back to a dict."""
    fragment = urlparse(url_or_hash).fragment if "#" in url_or_hash else url_or_hash.lstrip("#")
    params = parse_qs(fragment, keep_blank_values=False)
    z_values = params.get("z")
    if not z_values:
        raise ValueError("URL/hash does not contain a 'z' compressed payload parameter.")
    token = z_values[0].strip()
    pad = "=" * ((4 - len(token) % 4) % 4)
    compressed = base64.urlsafe_b64decode(token + pad)
    raw_bytes = zlib.decompress(compressed, wbits=-15)
    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Decoded aecviz payload is not a JSON object.")
    return data


def _plate_net_area(plate: Plate) -> float:
    gross = abs(polygon_signed_area(plate.polygon))
    openings_area = 0.0
    if plate.openings:
        for opening in plate.openings:
            openings_area += abs(polygon_signed_area(opening))
    return max(0.0, gross - openings_area)


def _wall_length(wall: Wall) -> float:
    return math.hypot(wall.end[0] - wall.start[0], wall.end[1] - wall.start[1])


def _plate_bounds(plate: Plate) -> Tuple[float, float, float, float]:
    xs = [pt[0] for pt in plate.polygon]
    ys = [pt[1] for pt in plate.polygon]
    return min(xs), max(xs), min(ys), max(ys)


def _check_grid_snap_drift(
    model: BuildingModel,
    snap_tolerance_ft: float,
) -> List[Dict[str, Any]]:
    advisories: List[Dict[str, Any]] = []
    x_grids = [(g.id, g.pos) for g in model.grids.x]
    y_grids = [(g.id, g.pos) for g in model.grids.y]

    def _find_drift(coord: float, grids: Sequence[Tuple[str, float]]) -> Optional[Tuple[str, float, float]]:
        for gid, gpos in grids:
            delta = abs(coord - gpos)
            if 1e-4 < delta <= snap_tolerance_ft:
                return gid, gpos, delta
        return None

    drift_hits: List[str] = []

    for w in model.walls:
        for end_name, pt in (("start", w.start), ("end", w.end)):
            hit_x = _find_drift(pt[0], x_grids)
            if hit_x:
                drift_hits.append(
                    f"wall '{w.id}' {end_name}.x={pt[0]:.3f} is {hit_x[2]:.3f} ft off X-grid '{hit_x[0]}' ({hit_x[1]:.3f})"
                )
            hit_y = _find_drift(pt[1], y_grids)
            if hit_y:
                drift_hits.append(
                    f"wall '{w.id}' {end_name}.y={pt[1]:.3f} is {hit_y[2]:.3f} ft off Y-grid '{hit_y[0]}' ({hit_y[1]:.3f})"
                )

    for b in model.beams:
        for end_name, pt in (("start", b.start), ("end", b.end)):
            hit_x = _find_drift(pt[0], x_grids)
            if hit_x:
                drift_hits.append(
                    f"beam '{b.id}' {end_name}.x={pt[0]:.3f} is {hit_x[2]:.3f} ft off X-grid '{hit_x[0]}' ({hit_x[1]:.3f})"
                )
            hit_y = _find_drift(pt[1], y_grids)
            if hit_y:
                drift_hits.append(
                    f"beam '{b.id}' {end_name}.y={pt[1]:.3f} is {hit_y[2]:.3f} ft off Y-grid '{hit_y[0]}' ({hit_y[1]:.3f})"
                )

    for c in model.columns:
        hit_x = _find_drift(c.pos[0], x_grids)
        if hit_x:
            drift_hits.append(
                f"column '{c.id}' pos.x={c.pos[0]:.3f} is {hit_x[2]:.3f} ft off X-grid '{hit_x[0]}' ({hit_x[1]:.3f})"
            )
        hit_y = _find_drift(c.pos[1], y_grids)
        if hit_y:
            drift_hits.append(
                f"column '{c.id}' pos.y={c.pos[1]:.3f} is {hit_y[2]:.3f} ft off Y-grid '{hit_y[0]}' ({hit_y[1]:.3f})"
            )

    if drift_hits:
        sample = "; ".join(drift_hits[:5])
        suffix = f" (+{len(drift_hits) - 5} more)" if len(drift_hits) > 5 else ""
        advisories.append(
            {
                "code": "grid_snap_drift",
                "severity": "warning",
                "message": (
                    f"Found {len(drift_hits)} element coordinate(s) within {snap_tolerance_ft:.2f} ft of a "
                    f"declared gridline without snapping: {sample}{suffix}."
                ),
            }
        )

    return advisories


def _check_roof_pitch_vs_walls(
    model: BuildingModel,
    level_elev: Dict[str, float],
    tolerance_ft: float,
) -> List[Dict[str, Any]]:
    advisories: List[Dict[str, Any]] = []

    for plate in model.plates:
        if plate.roof is None or plate.roof.pitch_deg <= _EPS:
            continue
        if plate.roof.type not in ("monoslope", "gable"):
            continue

        min_x, max_x, min_y, max_y = _plate_bounds(plate)
        base_z = level_elev[plate.level_id]
        tan_pitch = math.tan(math.radians(plate.roof.pitch_deg))

        if plate.roof.type == "monoslope":
            high_side = plate.roof.high_side
            if high_side in ("+x", "-x"):
                span = max_x - min_x
                high_coord = max_x if high_side == "+x" else min_x
                axis = "x"
            elif high_side in ("+y", "-y"):
                span = max_y - min_y
                high_coord = max_y if high_side == "+y" else min_y
                axis = "y"
            else:
                continue

            expected_high_z = base_z + span * tan_pitch
            for w in model.walls:
                if w.top_elevation is None:
                    continue
                if axis == "x":
                    on_high_edge = (
                        abs(w.start[0] - high_coord) <= 0.1
                        and abs(w.end[0] - high_coord) <= 0.1
                        and max(w.start[1], w.end[1]) > min_y + 0.1
                        and min(w.start[1], w.end[1]) < max_y - 0.1
                    )
                else:
                    on_high_edge = (
                        abs(w.start[1] - high_coord) <= 0.1
                        and abs(w.end[1] - high_coord) <= 0.1
                        and max(w.start[0], w.end[0]) > min_x + 0.1
                        and min(w.start[0], w.end[0]) < max_x - 0.1
                    )
                if on_high_edge and abs(w.top_elevation - expected_high_z) > tolerance_ft:
                    advisories.append(
                        {
                            "code": "roof_pitch_elevation_mismatch",
                            "severity": "warning",
                            "message": (
                                f"Monoslope roof plate '{plate.id}' (base {base_z:.2f} ft, pitch "
                                f"{plate.roof.pitch_deg:.1f} deg over {span:.2f} ft) implies high eave "
                                f"{expected_high_z:.2f} ft, but high-edge wall '{w.id}' has "
                                f"top_elevation={w.top_elevation:.2f} ft (delta "
                                f"{abs(w.top_elevation - expected_high_z):.2f} ft)."
                            ),
                        }
                    )

        elif plate.roof.type == "gable":
            ridge_dir = plate.roof.ridge_dir or "x"
            if ridge_dir == "x":
                half_span = 0.5 * (max_y - min_y)
                ridge_coord = 0.5 * (min_y + max_y)
                axis = "y"
            else:
                half_span = 0.5 * (max_x - min_x)
                ridge_coord = 0.5 * (min_x + max_x)
                axis = "x"

            expected_ridge_z = base_z + half_span * tan_pitch
            for w in model.walls:
                if w.top_elevation is None:
                    continue
                if axis == "x":
                    on_ridge = (
                        abs(w.start[0] - ridge_coord) <= 0.1
                        and abs(w.end[0] - ridge_coord) <= 0.1
                        and max(w.start[1], w.end[1]) > min_y + 0.1
                        and min(w.start[1], w.end[1]) < max_y - 0.1
                    )
                else:
                    on_ridge = (
                        abs(w.start[1] - ridge_coord) <= 0.1
                        and abs(w.end[1] - ridge_coord) <= 0.1
                        and max(w.start[0], w.end[0]) > min_x + 0.1
                        and min(w.start[0], w.end[0]) < max_x - 0.1
                    )
                if on_ridge and abs(w.top_elevation - expected_ridge_z) > tolerance_ft:
                    advisories.append(
                        {
                            "code": "roof_pitch_elevation_mismatch",
                            "severity": "warning",
                            "message": (
                                f"Gable roof plate '{plate.id}' (base {base_z:.2f} ft, pitch "
                                f"{plate.roof.pitch_deg:.1f} deg, half-span {half_span:.2f} ft) implies "
                                f"ridge {expected_ridge_z:.2f} ft, but ridge wall '{w.id}' has "
                                f"top_elevation={w.top_elevation:.2f} ft (delta "
                                f"{abs(w.top_elevation - expected_ridge_z):.2f} ft)."
                            ),
                        }
                    )

    return advisories


def analyze_building_model(
    model: BuildingModel,
    reference_area_sf: Optional[float] = None,
    area_tolerance_ratio: float = DEFAULT_AREA_TOLERANCE_RATIO,
    snap_tolerance_ft: float = DEFAULT_SNAP_TOLERANCE_FT,
    pitch_elev_tolerance_ft: float = DEFAULT_PITCH_ELEV_TOLERANCE_FT,
) -> Dict[str, Any]:
    """
    Compute deterministic geometric summary metrics and engineering advisories
    for a schema-validated BuildingModel.
    """
    level_elev: Dict[str, float] = {lvl.id: lvl.elevation for lvl in model.levels}

    all_x: List[float] = [g.pos for g in model.grids.x]
    all_y: List[float] = [g.pos for g in model.grids.y]
    all_z: List[float] = [lvl.elevation for lvl in model.levels]

    plate_areas_sf: Dict[str, float] = {}
    floor_area_sf = 0.0
    roof_area_sf = 0.0
    canopy_area_sf = 0.0
    floor_level_ids = set()
    roof_plate_level_ids = set()

    for p in model.plates:
        area = round(_plate_net_area(p), 2)
        plate_areas_sf[p.id] = area
        if p.kind == "floor":
            floor_area_sf += area
            floor_level_ids.add(p.level_id)
        elif p.kind == "roof":
            roof_area_sf += area
            roof_plate_level_ids.add(p.level_id)
        elif p.kind == "canopy":
            canopy_area_sf += area

        for x, y in p.polygon:
            all_x.append(x)
            all_y.append(y)

        if p.roof is not None and p.roof.pitch_deg > _EPS:
            min_x, max_x, min_y, max_y = _plate_bounds(p)
            base_z = level_elev[p.level_id]
            tan_p = math.tan(math.radians(p.roof.pitch_deg))
            if p.roof.type == "monoslope":
                span = (max_x - min_x) if p.roof.high_side in ("+x", "-x") else (max_y - min_y)
                all_z.append(base_z + span * tan_p)
            elif p.roof.type in ("gable", "hip"):
                ridge_dir = p.roof.ridge_dir or "x"
                half_span = 0.5 * ((max_y - min_y) if ridge_dir == "x" else (max_x - min_x))
                all_z.append(base_z + half_span * tan_p)

    wall_lengths_by_role: Dict[str, float] = {"exterior": 0.0, "interior": 0.0}
    wall_lengths_by_structural_role: Dict[str, float] = {
        "bearing": 0.0,
        "shear": 0.0,
        "both": 0.0,
        "partition": 0.0,
        "unspecified": 0.0,
    }
    wall_openings_count = 0
    wall_level_ids = set()

    for w in model.walls:
        length = _wall_length(w)
        wall_lengths_by_role[w.role] = wall_lengths_by_role.get(w.role, 0.0) + length
        srole = w.structural_role or "unspecified"
        wall_lengths_by_structural_role[srole] = wall_lengths_by_structural_role.get(srole, 0.0) + length
        wall_level_ids.add(w.level_id)
        if w.openings:
            wall_openings_count += len(w.openings)
        all_x.extend([w.start[0], w.end[0]])
        all_y.extend([w.start[1], w.end[1]])
        if w.top_elevation is not None:
            all_z.append(w.top_elevation)

    for b in model.beams:
        all_x.extend([b.start[0], b.end[0]])
        all_y.extend([b.start[1], b.end[1]])

    for c in model.columns:
        all_x.append(c.pos[0])
        all_y.append(c.pos[1])
        if c.top_elevation is not None:
            all_z.append(c.top_elevation)

    story_level_ids = (floor_level_ids | wall_level_ids) - roof_plate_level_ids
    stories = max(1, len(story_level_ids)) if story_level_ids else max(1, len(model.levels) - 1)

    min_x, max_x = (min(all_x), max(all_x)) if all_x else (0.0, 0.0)
    min_y, max_y = (min(all_y), max(all_y)) if all_y else (0.0, 0.0)
    min_z, max_z = (min(all_z), max(all_z)) if all_z else (0.0, 0.0)

    advisories: List[Dict[str, Any]] = []

    if reference_area_sf is not None and reference_area_sf > 0:
        basis_label = "floor_area_sf" if floor_area_sf > _EPS else "roof_area_sf"
        computed_area = floor_area_sf if floor_area_sf > _EPS else roof_area_sf
        delta_sf = computed_area - reference_area_sf
        delta_ratio = abs(delta_sf) / reference_area_sf
        if delta_ratio > area_tolerance_ratio:
            advisories.append(
                {
                    "code": "area_reconciliation_delta",
                    "severity": "warning",
                    "message": (
                        f"Computed {basis_label} ({computed_area:.1f} SF) differs from reference_area_sf "
                        f"({reference_area_sf:.1f} SF) by {delta_sf:+.1f} SF ({delta_ratio * 100:.1f}%, "
                        f"threshold {area_tolerance_ratio * 100:.0f}%)."
                    ),
                }
            )

    advisories.extend(_check_roof_pitch_vs_walls(model, level_elev, tolerance_ft=pitch_elev_tolerance_ft))
    advisories.extend(_check_grid_snap_drift(model, snap_tolerance_ft=snap_tolerance_ft))

    plates_with_loads = [p.id for p in model.plates if p.dead_psf is not None or p.live_psf is not None]
    walls_with_loads = [w.id for w in model.walls if w.dead_psf is not None]
    if plates_with_loads or walls_with_loads:
        advisories.append(
            {
                "code": "embedded_unit_loads_present",
                "severity": "info",
                "message": (
                    f"Model contains optional unit loads on {len(plates_with_loads)} plate(s) and "
                    f"{len(walls_with_loads)} wall(s). Preserved as-is; design-criteria remains the "
                    f"canonical source for gravity load assemblies."
                ),
            }
        )

    max_level_elev = max(lvl.elevation for lvl in model.levels)
    summary = {
        "stories": stories,
        "x_grid_count": len(model.grids.x),
        "y_grid_count": len(model.grids.y),
        "level_count": len(model.levels),
        "max_level_elevation_ft": round(max_level_elev, 4),
        "plate_count": len(model.plates),
        "wall_count": len(model.walls),
        "beam_count": len(model.beams),
        "column_count": len(model.columns),
        "wall_openings_count": wall_openings_count,
        "levels": [
            {"id": lvl.id, "label": lvl.label, "elevation_ft": round(lvl.elevation, 4)}
            for lvl in model.levels
        ],
        "bounding_box_ft": {
            "min_x": round(min_x, 4),
            "max_x": round(max_x, 4),
            "min_y": round(min_y, 4),
            "max_y": round(max_y, 4),
            "min_z": round(min_z, 4),
            "max_z": round(max_z, 4),
            "length_x": round(max_x - min_x, 4),
            "width_y": round(max_y - min_y, 4),
            "max_height_z": round(max_z - min_z, 4),
        },
        "floor_area_sf": round(floor_area_sf, 2),
        "roof_area_sf": round(roof_area_sf, 2),
        "canopy_area_sf": round(canopy_area_sf, 2),
        "plate_areas_sf": plate_areas_sf,
        "wall_lengths_ft": {
            "by_role": {k: round(v, 2) for k, v in wall_lengths_by_role.items()},
            "by_structural_role": {k: round(v, 2) for k, v in wall_lengths_by_structural_role.items()},
        },
    }

    return {
        "summary": summary,
        "advisories": advisories,
    }
