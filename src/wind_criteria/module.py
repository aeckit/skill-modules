from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from aeckit.runtime import (
    ComputeResult,
    FieldSpec,
    ProvenanceField,
    ResolverResult,
    SkillModule,
    StepSpec,
    TraceEntry,
)
from aeclib.us.structural.wind import (
    DEFAULT_CONSERVATIVE_KE,
    DEFAULT_ENCLOSURE_CLASSIFICATION,
    DEFAULT_RISK_CATEGORY,
    EnclosureClassification,
    ExposureCategory,
    RiskCategory,
    build_wind_criteria,
    get_exposure_category,
    get_kzt,
)

Geocoder = Callable[[str], Optional[Tuple[float, float]]]

VERIFICATION_APP_URL = "https://aeclib.github.io/wind-criteria-tools/"
_LAT_LON_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$")


def parse_lat_lon(raw: str) -> Optional[Tuple[float, float]]:
    """Parse a direct 'lat, lon' coordinate string, returning (lat, lon) or None."""
    match = _LAT_LON_RE.match(raw)
    if not match:
        return None
    lat = float(match.group(1))
    lon = float(match.group(2))
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return lat, lon


def _build_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        import certifi  # type: ignore[import-untyped]

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx


def _http_get_json(url: str, headers: Dict[str, str], timeout_s: float = 4.0) -> Optional[Any]:
    try:
        req = Request(url, headers=headers)
        with urlopen(req, timeout=timeout_s, context=_build_ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except URLError as exc:
        if not isinstance(getattr(exc, "reason", None), ssl.SSLError):
            return None
    except (TimeoutError, OSError, ValueError):
        return None

    curl_bin = shutil.which("curl")
    if not curl_bin:
        return None

    cmd = [curl_bin, "-fsSL", "--max-time", str(timeout_s)]
    for k, v in headers.items():
        cmd.extend(["-H", f"{k}: {v}"])
    cmd.append(url)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 2.0, check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        return json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def geocode_address(address: str, timeout_s: float = 4.0) -> Optional[Tuple[float, float]]:
    """
    Resolve a street address to (lat, lon) using Photon with OpenStreetMap Nominatim fallback.

    Returns None gracefully if offline, disabled via AECKIT_DISABLE_GEOCODER=1, or no match is found.
    """
    if os.environ.get("AECKIT_DISABLE_GEOCODER") == "1":
        return None

    headers = {"User-Agent": "aeckit-skill-modules/0.1.0", "Accept": "application/json"}

    # Primary: Photon
    try:
        qs = urlencode({"q": address, "limit": "1"})
        payload = _http_get_json(f"https://photon.komoot.io/api/?{qs}", headers=headers, timeout_s=timeout_s)
        features = payload.get("features") if isinstance(payload, dict) else None
        if features:
            lon, lat = features[0]["geometry"]["coordinates"]
            return float(lat), float(lon)
    except (ValueError, KeyError, TypeError, IndexError):
        pass

    # Fallback: OpenStreetMap Nominatim
    try:
        qs = urlencode({"q": address, "format": "json", "limit": "1"})
        results = _http_get_json(
            f"https://nominatim.openstreetmap.org/search?{qs}", headers=headers, timeout_s=timeout_s
        )
        if isinstance(results, list) and results:
            return float(results[0]["lat"]), float(results[0]["lon"])
    except (ValueError, KeyError, TypeError, IndexError):
        pass

    return None


def build_verification_map_url(lat: float, lon: float, location: str = "") -> str:
    """Build a shareable wind-criteria-tools verification URL for the given coordinates."""
    params: Dict[str, str] = {"lat": f"{lat:.6f}", "lon": f"{lon:.6f}"}
    if location:
        params["q"] = location
    return f"{VERIFICATION_APP_URL}?{urlencode(params)}"


class WindCriteriaModule(SkillModule):
    """
    TurboTax-style skill module orchestrating ASCE 7-22 Chapter 26 wind criteria functions in aeclib.

    Automatically resolves K_zt and Exposure Category via aeclib's coordinate lookup grids when the
    project location falls inside a supported regional boundary (e.g., Honolulu County / Oahu),
    falling back seamlessly to guided manual inputs elsewhere.
    """

    name = "wind-criteria"
    version = "0.2.0"
    standard = "ASCE 7-22 Chapter 26"
    description = "Collect and validate site wind design criteria using aeclib."
    ssot_key = "wind_criteria"
    skill_path = Path(__file__).parent / "SKILL.md"

    def __init__(self, geocoder: Optional[Geocoder] = None) -> None:
        self.geocoder: Geocoder = geocoder if geocoder is not None else geocode_address

    def fields(self) -> List[FieldSpec]:
        return [
            FieldSpec(
                name="location",
                field_type="string",
                prompt="Project location (street address, city/state, or 'lat, lon')",
                ssot_paths=("address", "location", "project.address"),
            ),
            FieldSpec(
                name="latitude",
                field_type="float",
                prompt="Site latitude (WGS84 decimal degrees)",
                min_value=-90.0,
                max_value=90.0,
            ),
            FieldSpec(
                name="longitude",
                field_type="float",
                prompt="Site longitude (WGS84 decimal degrees)",
                min_value=-180.0,
                max_value=180.0,
            ),
            FieldSpec(
                name="basic_wind_speed_mph",
                field_type="float",
                prompt="Basic wind speed V from ASCE Hazard Tool or local AHJ",
                exclusive_min=0.0,
                unit="mph",
            ),
            FieldSpec(
                name="risk_category",
                field_type="enum",
                prompt="Building Risk Category",
                choices=[c.value for c in RiskCategory],
                default=DEFAULT_RISK_CATEGORY.value,
            ),
            FieldSpec(
                name="exposure_category",
                field_type="enum",
                prompt="Surface roughness Exposure Category (B=urban/suburban, C=open terrain, D=coastal)",
                choices=[c.value for c in ExposureCategory],
            ),
            FieldSpec(
                name="isolated_hill_or_escarpment",
                field_type="bool",
                prompt="Is the structure sited on an isolated hill, ridge, or escarpment?",
                default=False,
            ),
            FieldSpec(
                name="k_zt",
                field_type="float",
                prompt="Site topographic factor K_zt",
                min_value=1.0,
            ),
            FieldSpec(
                name="use_conservative_ke",
                field_type="bool",
                prompt="Use conservative ground elevation factor K_e?",
                default=DEFAULT_CONSERVATIVE_KE,
            ),
            FieldSpec(
                name="site_elevation_ft",
                field_type="float",
                prompt="Site ground elevation above sea level",
                unit="ft",
            ),
            FieldSpec(
                name="enclosure_classification",
                field_type="enum",
                prompt="Building enclosure classification",
                choices=[c.value for c in EnclosureClassification],
                default=DEFAULT_ENCLOSURE_CLASSIFICATION.value,
            ),
        ]

    def steps(self) -> List[StepSpec]:
        return [
            StepSpec(
                id="site_location",
                title="Site Location & Coordinate Criteria Lookup",
                inputs=["location"],
                resolver=self._resolve_site_location,
            ),
            StepSpec(
                id="wind_speed_and_risk",
                title="Basic Wind Speed & Risk Category",
                inputs=["basic_wind_speed_mph", "risk_category"],
            ),
            StepSpec(
                id="exposure",
                title="Exposure Category",
                inputs=["exposure_category"],
                depends_on=["site_location"],
            ),
            StepSpec(
                id="topography",
                title="Topographic Screening",
                inputs=["isolated_hill_or_escarpment"],
                depends_on=["site_location"],
            ),
            StepSpec(
                id="topography_factor",
                title="Site Topographic Factor",
                inputs=["k_zt"],
                depends_on=["topography"],
                skip_if=lambda s: not s.get("isolated_hill_or_escarpment"),
            ),
            StepSpec(
                id="elevation_and_enclosure",
                title="Ground Elevation & Enclosure Classification",
                inputs=["use_conservative_ke", "enclosure_classification"],
            ),
            StepSpec(
                id="site_elevation",
                title="Site Ground Elevation",
                inputs=["site_elevation_ft"],
                depends_on=["elevation_and_enclosure"],
                skip_if=lambda s: bool(s.get("use_conservative_ke", DEFAULT_CONSERVATIVE_KE)),
            ),
            StepSpec(
                id="finalize_criteria",
                title="Build Wind Design Criteria",
                compute=self._compute_criteria,
            ),
        ]

    def _resolve_site_location(self, state: Dict[str, Any]) -> ResolverResult:
        location = str(state["location"])
        coords: Optional[Tuple[float, float]] = None

        if state.get("latitude") is not None and state.get("longitude") is not None:
            coords = (float(state["latitude"]), float(state["longitude"]))
        else:
            coords = parse_lat_lon(location)
            if coords is None:
                coords = self.geocoder(location)

        if coords is None:
            return ResolverResult()

        lat, lon = coords
        resolved_fields: Dict[str, ProvenanceField] = {
            "latitude": ProvenanceField(round(lat, 6), "lookup_cached", ref="geocoded"),
            "longitude": ProvenanceField(round(lon, 6), "lookup_cached", ref="geocoded"),
        }
        trace_entries: List[TraceEntry] = []

        kzt_val = get_kzt(lat, lon)
        exp_val = get_exposure_category(lat, lon)
        map_url = build_verification_map_url(lat, lon, location)

        if kzt_val is not None:
            note = (
                "Sheltered valley contour (< 1.0); confirm local code cycle vs. Appendix W effective V maps"
                if kzt_val < 1.0
                else f"Verify map exhibit: {map_url}"
            )
            resolved_fields["k_zt"] = ProvenanceField(
                value=kzt_val,
                source="lookup_cached",
                ref="aeclib.us.structural.wind.get_kzt",
                notes=note,
            )
            resolved_fields["isolated_hill_or_escarpment"] = ProvenanceField(
                value=bool(kzt_val != 1.0),
                source="lookup_cached",
                ref="aeclib.us.structural.wind.get_kzt",
            )
            trace_entries.append(
                TraceEntry(
                    step="site_location",
                    parameter="k_zt",
                    value=kzt_val,
                    code_ref="aeclib.us.structural.wind.get_kzt",
                    source="lookup_cached",
                    note=note,
                )
            )

        if exp_val is not None:
            resolved_fields["exposure_category"] = ProvenanceField(
                value=exp_val.value,
                source="lookup_cached",
                ref="aeclib.us.structural.wind.get_exposure_category",
                notes=f"Verify map exhibit: {map_url}",
            )
            trace_entries.append(
                TraceEntry(
                    step="site_location",
                    parameter="exposure_category",
                    value=exp_val.value,
                    code_ref="aeclib.us.structural.wind.get_exposure_category",
                    source="lookup_cached",
                    note=f"Verify map exhibit: {map_url}",
                )
            )

        if kzt_val is not None or exp_val is not None:
            resolved_fields["verification_map_url"] = ProvenanceField(
                value=map_url,
                source="lookup_cached",
                ref="wind-criteria-tools",
            )

        return ResolverResult(fields=resolved_fields, trace=trace_entries)

    def _compute_criteria(self, state: Dict[str, Any]) -> ComputeResult:
        use_conservative_ke = bool(state["use_conservative_ke"])
        elevation_ft = None if use_conservative_ke else float(state["site_elevation_ft"])

        has_grid_kzt = (
            state.get("latitude") is not None
            and state.get("longitude") is not None
            and get_kzt(float(state["latitude"]), float(state["longitude"])) is not None
        )
        k_zt = float(state["k_zt"]) if (state.get("isolated_hill_or_escarpment") or has_grid_kzt) else None

        # Delegate all building-code defaults, bounds, and factor calculations to aeclib
        criteria = build_wind_criteria(
            basic_wind_speed_mph=float(state["basic_wind_speed_mph"]),
            exposure_category=state["exposure_category"],
            risk_category=state["risk_category"],
            enclosure_classification=state["enclosure_classification"],
            elevation_ft=elevation_ft,
            conservative_ke=use_conservative_ke,
            k_zt=k_zt,
            allow_topographic_sheltering=has_grid_kzt,
        )

        outputs: Dict[str, Any] = {
            "standard": self.standard,
            "location": state["location"],
            **criteria,
        }
        if state.get("latitude") is not None and state.get("longitude") is not None:
            outputs["latitude"] = float(state["latitude"])
            outputs["longitude"] = float(state["longitude"])
        if state.get("verification_map_url"):
            outputs["verification_map_url"] = state["verification_map_url"]

        derived_fields: Dict[str, ProvenanceField] = {
            "k_d": ProvenanceField(criteria["k_d"], "derived", ref="aeclib.us.structural.wind.get_kd"),
            "k_e": ProvenanceField(criteria["k_e"], "derived", ref="aeclib.us.structural.wind.calc_ke"),
            "gc_pi_pos": ProvenanceField(criteria["gc_pi_pos"], "derived", ref="aeclib.us.structural.wind.get_gcpi"),
            "gc_pi_neg": ProvenanceField(criteria["gc_pi_neg"], "derived", ref="aeclib.us.structural.wind.get_gcpi"),
        }
        if not state.get("isolated_hill_or_escarpment") and not has_grid_kzt:
            derived_fields["k_zt"] = ProvenanceField(
                criteria["k_zt"], "derived", ref="aeclib.us.structural.wind.DEFAULT_K_ZT"
            )

        trace_entries = [
            TraceEntry(
                step="finalize_criteria",
                parameter="k_d",
                value=criteria["k_d"],
                code_ref="aeclib.us.structural.wind.get_kd",
            ),
            TraceEntry(
                step="finalize_criteria",
                parameter="k_e",
                value=criteria["k_e"],
                code_ref="aeclib.us.structural.wind.calc_ke",
            ),
            TraceEntry(
                step="finalize_criteria",
                parameter="k_zt",
                value=criteria["k_zt"],
                code_ref="aeclib.us.structural.wind.get_kzt"
                if has_grid_kzt
                else "aeclib.us.structural.wind.build_wind_criteria",
            ),
            TraceEntry(
                step="finalize_criteria",
                parameter="gc_pi",
                value=f"+{criteria['gc_pi_pos']} / {criteria['gc_pi_neg']}",
                code_ref="aeclib.us.structural.wind.get_gcpi",
            ),
        ]

        return ComputeResult(outputs=outputs, fields=derived_fields, trace=trace_entries)
