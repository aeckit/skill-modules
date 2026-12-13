from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from aeckit.runtime import (
    ComputeResult,
    FieldSpec,
    ProvenanceField,
    ResolverResult,
    SkillModule,
    StepSpec,
    TraceEntry,
)
from aeclib.us.structural.constants import AsceEdition
from aeclib.us.structural.live_loads import LiveLoadUse, get_minimum_live_load
from aeclib.us.structural.seismic import (
    DEFAULT_LFRS_TYPE,
    DEFAULT_LONG_PERIOD_TL_SEC,
    LFRS_PARAMETERS,
    LfrsType,
    SeismicSiteClass,
    calc_design_spectrum,
    get_seismic_design_category,
    get_seismic_importance_factor,
)
from aeclib.us.structural.wind import (
    DEFAULT_CONSERVATIVE_KE,
    DEFAULT_ENCLOSURE_CLASSIFICATION,
    DEFAULT_RISK_CATEGORY,
    EnclosureClassification,
    ExposureCategory,
    RiskCategory,
    build_wind_criteria,
    get_basic_wind_speed,
    get_exposure_category,
    get_kzt,
)

from wind_criteria.module import (
    Geocoder,
    build_verification_map_url,
    geocode_address,
    parse_lat_lon,
)

try:
    from design_criteria.usgs import UsgsFetcher, fetch_usgs_seismic_design
except ImportError:  # pragma: no cover - fallback when loaded standalone via --modules-dir
    import importlib.util as _importlib_util

    _usgs_spec = _importlib_util.spec_from_file_location("_design_criteria_usgs", Path(__file__).parent / "usgs.py")
    assert _usgs_spec is not None and _usgs_spec.loader is not None
    _usgs_mod = _importlib_util.module_from_spec(_usgs_spec)
    _usgs_spec.loader.exec_module(_usgs_mod)
    UsgsFetcher = _usgs_mod.UsgsFetcher  # type: ignore[misc]
    fetch_usgs_seismic_design = _usgs_mod.fetch_usgs_seismic_design

SITE_CLASS_CHOICES: List[str] = ["DEFAULT", "A", "B", "BC", "C", "CD", "D", "DE", "E"]

ROOF_LIVE_USE_CHOICES: List[str] = [
    LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
    LiveLoadUse.ROOFS_GARDENS.value,
    LiveLoadUse.ROOFS_ASSEMBLY.value,
]

FLOOR_LIVE_USE_CHOICES: List[str] = [
    LiveLoadUse.RESIDENTIAL_OTHER_AREAS.value,
    LiveLoadUse.RESIDENTIAL_HABITABLE_ATTICS_SLEEPING.value,
    LiveLoadUse.RESIDENTIAL_HOTELS_MULTIFAMILY_PRIVATE.value,
]

ATTIC_TYPE_TO_LIVE_USE: Dict[str, Optional[LiveLoadUse]] = {
    "none": None,
    "uninhabitable_no_storage": LiveLoadUse.RESIDENTIAL_ONE_TWO_FAMILY_UNINHABITABLE_ATTIC_LOW,
    "uninhabitable_with_storage": LiveLoadUse.RESIDENTIAL_ONE_TWO_FAMILY_UNINHABITABLE_ATTIC_HIGH,
    "habitable": LiveLoadUse.RESIDENTIAL_HABITABLE_ATTICS_SLEEPING,
}

DEFAULT_ROOF_DEAD_LOAD_PSF: float = 15.0
DEFAULT_EXTERIOR_WALL_DEAD_LOAD_PSF: float = 12.0
DEFAULT_FLOOR_DEAD_LOAD_PSF: float = 15.0
DEFAULT_ATTIC_TYPE: str = "uninhabitable_no_storage"


def _validate_site_class_choice(value: str) -> str:
    upper = str(value).strip().upper()
    if upper == "F":
        raise ValueError(
            "Site Class F requires a site-specific geotechnical ground motion hazard analysis "
            "per ASCE 7-22 Section 11.4.7 and cannot be resolved automatically."
        )
    return upper


class DesignCriteriaModule(SkillModule):
    """
    Unified ASCE 7-22 / IBC 2024 Structural Design Criteria skill module.

    Collects shared site and Risk Category parameters once, then resolves:
    - Wind design criteria via aeclib (with automatic Oahu K_zt & Exposure lookup)
    - Seismic design criteria via the USGS ASCE 7-22 Building Codes API + aeclib
      (falling back seamlessly to manual S_s / S_1 inputs via aeclib if offline)
    - Gravity dead & live load criteria via aeclib IBC Table 1607.1 lookups
    """

    name = "design-criteria"
    version = "0.1.0"
    standard = "ASCE 7-22 / IBC 2024"
    description = (
        "Collect, resolve, and validate unified Gravity, Wind, and Seismic structural design criteria "
        "using aeclib and the USGS ASCE 7-22 API."
    )
    ssot_key = "design_criteria"
    skill_path = Path(__file__).parent / "SKILL.md"

    def __init__(
        self,
        geocoder: Optional[Geocoder] = None,
        usgs_fetcher: Optional[UsgsFetcher] = None,
    ) -> None:
        self.geocoder: Geocoder = geocoder if geocoder is not None else geocode_address
        self.usgs_fetcher: UsgsFetcher = usgs_fetcher if usgs_fetcher is not None else fetch_usgs_seismic_design

    def fields(self) -> List[FieldSpec]:
        return [
            # --- Site & General ---
            FieldSpec(
                name="location",
                field_type="string",
                prompt="Project location (street address, city/state, or 'lat, lon')",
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
                name="risk_category",
                field_type="enum",
                prompt="Building Risk Category (ASCE 7-22 Table 1.5-1)",
                choices=[c.value for c in RiskCategory],
                default=DEFAULT_RISK_CATEGORY.value,
                ref="ASCE 7-22 Table 1.5-1",
            ),
            # --- Wind (ASCE 7-22 Chapter 26) ---
            FieldSpec(
                name="basic_wind_speed_mph",
                field_type="float",
                prompt="Basic wind speed V (3-sec gust, Risk Category) from ASCE Hazard Tool or local AHJ",
                exclusive_min=0.0,
                unit="mph",
                ref="ASCE 7-22 Section 26.5",
            ),
            FieldSpec(
                name="exposure_category",
                field_type="enum",
                prompt="Surface roughness Exposure Category (B=urban/suburban, C=open terrain, D=coastal)",
                choices=[c.value for c in ExposureCategory],
                ref="ASCE 7-22 Section 26.7.3",
            ),
            FieldSpec(
                name="isolated_hill_or_escarpment",
                field_type="bool",
                prompt="Is the structure sited on an isolated hill, ridge, or escarpment?",
                default=False,
                ref="ASCE 7-22 Section 26.8",
            ),
            FieldSpec(
                name="k_zt",
                field_type="float",
                prompt="Site topographic factor K_zt",
                min_value=1.0,
                ref="ASCE 7-22 Section 26.8",
            ),
            FieldSpec(
                name="use_conservative_ke",
                field_type="bool",
                prompt="Use conservative ground elevation factor K_e = 1.00?",
                default=DEFAULT_CONSERVATIVE_KE,
                ref="ASCE 7-22 Table 26.9-1",
            ),
            FieldSpec(
                name="site_elevation_ft",
                field_type="float",
                prompt="Site ground elevation above sea level",
                unit="ft",
                ref="ASCE 7-22 Table 26.9-1",
            ),
            FieldSpec(
                name="enclosure_classification",
                field_type="enum",
                prompt="Building enclosure classification",
                choices=[c.value for c in EnclosureClassification],
                default=DEFAULT_ENCLOSURE_CLASSIFICATION.value,
                ref="ASCE 7-22 Section 26.2 / Table 26.13-1",
            ),
            # --- Seismic (ASCE 7-22 Chapters 11 & 12) ---
            FieldSpec(
                name="site_class",
                field_type="enum",
                prompt="NEHRP Soil Site Class (use DEFAULT when no geotechnical report is available)",
                choices=SITE_CLASS_CHOICES + ["F"],
                default="DEFAULT",
                validator=_validate_site_class_choice,
                ref="ASCE 7-22 Table 20.2-1 / Section 11.4.3",
            ),
            FieldSpec(
                name="lfrs_type",
                field_type="enum",
                prompt="Primary seismic Lateral Force-Resisting System (LFRS)",
                choices=[c.value for c in LfrsType],
                default=DEFAULT_LFRS_TYPE.value,
                ref="ASCE 7-22 Table 12.2-1",
            ),
            FieldSpec(
                name="s_s",
                field_type="float",
                prompt="Mapped MCE_R short-period spectral acceleration S_S (in g)",
                min_value=0.0,
                unit="g",
                ref="ASCE 7-22 Chapter 22",
            ),
            FieldSpec(
                name="s_1",
                field_type="float",
                prompt="Mapped MCE_R 1-second spectral acceleration S_1 (in g)",
                min_value=0.0,
                unit="g",
                ref="ASCE 7-22 Chapter 22",
            ),
            FieldSpec(
                name="t_l_sec",
                field_type="float",
                prompt="Long-period transition period T_L",
                exclusive_min=0.0,
                default=DEFAULT_LONG_PERIOD_TL_SEC,
                unit="s",
                ref="ASCE 7-22 Chapter 22",
            ),
            # --- Gravity (Dead & Live Loads) ---
            FieldSpec(
                name="roof_dead_load_psf",
                field_type="float",
                prompt="Roof assembly dead load D_roof (roofing, sheathing, framing, insulation, ceiling)",
                exclusive_min=0.0,
                default=DEFAULT_ROOF_DEAD_LOAD_PSF,
                unit="psf",
            ),
            FieldSpec(
                name="roof_live_use",
                field_type="enum",
                prompt="Roof live load occupancy classification",
                choices=ROOF_LIVE_USE_CHOICES,
                default=LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
                ref="IBC 2024 Table 1607.1",
            ),
            FieldSpec(
                name="exterior_wall_dead_load_psf",
                field_type="float",
                prompt="Exterior wall assembly dead load D_wall",
                exclusive_min=0.0,
                default=DEFAULT_EXTERIOR_WALL_DEAD_LOAD_PSF,
                unit="psf",
            ),
            FieldSpec(
                name="attic_type",
                field_type="enum",
                prompt="Attic space classification (for ceiling / truss bottom chord live load)",
                choices=list(ATTIC_TYPE_TO_LIVE_USE.keys()),
                default=DEFAULT_ATTIC_TYPE,
                ref="IBC 2024 Table 1607.1",
            ),
            FieldSpec(
                name="has_elevated_floors",
                field_type="bool",
                prompt="Does the building have elevated framed floors (2+ stories or raised wood floor)?",
                default=False,
            ),
            FieldSpec(
                name="floor_dead_load_psf",
                field_type="float",
                prompt="Elevated floor assembly dead load D_floor",
                exclusive_min=0.0,
                default=DEFAULT_FLOOR_DEAD_LOAD_PSF,
                unit="psf",
            ),
            FieldSpec(
                name="floor_live_use",
                field_type="enum",
                prompt="Elevated floor live load occupancy classification",
                choices=FLOOR_LIVE_USE_CHOICES,
                default=LiveLoadUse.RESIDENTIAL_OTHER_AREAS.value,
                ref="IBC 2024 Table 1607.1",
            ),
            FieldSpec(
                name="has_garage",
                field_type="bool",
                prompt="Does the building include an attached or detached passenger vehicle garage?",
                default=True,
                ref="IBC 2024 Table 1607.1",
            ),
        ]

    def steps(self) -> List[StepSpec]:
        return [
            StepSpec(
                id="site_location",
                title="Site Location & Oahu Wind Grid Lookup",
                inputs=["location"],
                resolver=self._resolve_site_location,
            ),
            StepSpec(
                id="general_and_wind_inputs",
                title="Risk Category & Core Wind Inputs",
                inputs=[
                    "risk_category",
                    "use_conservative_ke",
                    "enclosure_classification",
                ],
            ),
            StepSpec(
                id="wind_speed_lookup",
                title="Regional Basic Wind Speed Lookup",
                inputs=[],
                depends_on=["site_location", "general_and_wind_inputs"],
                resolver=self._resolve_wind_speed,
            ),
            StepSpec(
                id="wind_speed",
                title="Basic Wind Speed",
                inputs=["basic_wind_speed_mph"],
                depends_on=["wind_speed_lookup"],
            ),
            StepSpec(
                id="wind_exposure",
                title="Wind Exposure Category",
                inputs=["exposure_category"],
                depends_on=["site_location"],
            ),
            StepSpec(
                id="wind_topography",
                title="Wind Topographic Screening",
                inputs=["isolated_hill_or_escarpment"],
                depends_on=["site_location"],
            ),
            StepSpec(
                id="wind_topography_factor",
                title="Site Topographic Factor K_zt",
                inputs=["k_zt"],
                depends_on=["wind_topography"],
                skip_if=lambda s: not s.get("isolated_hill_or_escarpment"),
            ),
            StepSpec(
                id="wind_site_elevation",
                title="Site Ground Elevation",
                inputs=["site_elevation_ft"],
                depends_on=["general_and_wind_inputs"],
                skip_if=lambda s: bool(s.get("use_conservative_ke", DEFAULT_CONSERVATIVE_KE)),
            ),
            StepSpec(
                id="seismic_inputs",
                title="Seismic Site Class & LFRS Selection",
                inputs=["site_class", "lfrs_type"],
            ),
            StepSpec(
                id="seismic_lookup",
                title="USGS ASCE 7-22 Seismic Ground Motion Lookup",
                inputs=[],
                depends_on=["site_location", "general_and_wind_inputs", "seismic_inputs"],
                resolver=self._resolve_seismic_usgs,
            ),
            StepSpec(
                id="seismic_manual_fallback",
                title="Manual Seismic Ground Motion Parameters (USGS Fallback)",
                inputs=["s_s", "s_1", "t_l_sec"],
                depends_on=["seismic_lookup"],
                skip_if=lambda s: s.get("s_ds") is not None and s.get("s_d1") is not None,
            ),
            StepSpec(
                id="gravity_inputs",
                title="Gravity Dead & Live Load Criteria",
                inputs=[
                    "roof_dead_load_psf",
                    "roof_live_use",
                    "exterior_wall_dead_load_psf",
                    "attic_type",
                    "has_elevated_floors",
                    "has_garage",
                ],
            ),
            StepSpec(
                id="elevated_floor_inputs",
                title="Elevated Floor Dead & Live Loads",
                inputs=["floor_dead_load_psf", "floor_live_use"],
                depends_on=["gravity_inputs"],
                skip_if=lambda s: not s.get("has_elevated_floors"),
            ),
            StepSpec(
                id="finalize_design_criteria",
                title="Assemble & Validate Structural Design Criteria",
                compute=self._compute_design_criteria,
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

    def _resolve_wind_speed(self, state: Dict[str, Any]) -> ResolverResult:
        lat = state.get("latitude")
        lon = state.get("longitude")
        if lat is None or lon is None:
            return ResolverResult()

        risk_category = state.get("risk_category")
        try:
            v_mph = get_basic_wind_speed(float(lat), float(lon), risk_category=risk_category)
        except ValueError:
            # Embedded regional wind speed grid currently supports Risk Category II only;
            # fall back seamlessly to manual basic_wind_speed_mph input for other risk categories.
            return ResolverResult()

        if v_mph is None:
            return ResolverResult()

        location = str(state.get("location") or "")
        map_url = state.get("verification_map_url") or build_verification_map_url(float(lat), float(lon), location)
        note = f"Honolulu Risk Category II ultimate wind speed grid; verify map exhibit: {map_url}"
        resolved_fields: Dict[str, ProvenanceField] = {
            "basic_wind_speed_mph": ProvenanceField(
                value=v_mph,
                source="lookup_cached",
                ref="aeclib.us.structural.wind.get_basic_wind_speed",
                notes=note,
            ),
            "verification_map_url": ProvenanceField(
                value=map_url,
                source="lookup_cached",
                ref="wind-criteria-tools",
            ),
        }
        trace_entries = [
            TraceEntry(
                step="wind_speed_lookup",
                parameter="basic_wind_speed_mph",
                value=v_mph,
                unit="mph",
                code_ref="aeclib.us.structural.wind.get_basic_wind_speed",
                source="lookup_cached",
                note=note,
            )
        ]
        return ResolverResult(fields=resolved_fields, trace=trace_entries)

    def _resolve_seismic_usgs(self, state: Dict[str, Any]) -> ResolverResult:
        lat = state.get("latitude")
        lon = state.get("longitude")
        if lat is None or lon is None:
            return ResolverResult()

        risk_category = str(state["risk_category"])
        site_class = str(state["site_class"])
        location = str(state.get("location") or "Project")

        usgs = self.usgs_fetcher(float(lat), float(lon), risk_category, site_class, location)
        if not usgs:
            return ResolverResult()

        ref = "usgs.building_codes.asce7_22"
        url = str(usgs.get("request_url") or "")
        resolved_fields: Dict[str, ProvenanceField] = {}
        trace_entries: List[TraceEntry] = []

        field_specs = [
            ("s_s", "g"),
            ("s_1", "g"),
            ("s_ms", "g"),
            ("s_m1", "g"),
            ("s_ds", "g"),
            ("s_d1", "g"),
            ("t_l_sec", "s"),
            ("pga_m", "g"),
        ]
        for key, unit in field_specs:
            val = usgs.get(key)
            if val is not None:
                resolved_fields[key] = ProvenanceField(
                    value=float(val),
                    source="lookup_cached",
                    ref=ref,
                    notes=url,
                )
                trace_entries.append(
                    TraceEntry(
                        step="seismic_lookup",
                        parameter=key,
                        value=float(val),
                        code_ref=ref,
                        unit=unit,
                        source="lookup_cached",
                        note=url,
                    )
                )

        if usgs.get("usgs_sdc"):
            resolved_fields["usgs_sdc"] = ProvenanceField(
                value=str(usgs["usgs_sdc"]),
                source="lookup_cached",
                ref=ref,
                notes=url,
            )
        if url:
            resolved_fields["usgs_request_url"] = ProvenanceField(
                value=url,
                source="lookup_cached",
                ref=ref,
            )

        return ResolverResult(fields=resolved_fields, trace=trace_entries)

    def _compute_design_criteria(self, state: Dict[str, Any]) -> ComputeResult:
        # 1. Wind Design Criteria (ASCE 7-22 Chapter 26 via aeclib)
        use_conservative_ke = bool(state["use_conservative_ke"])
        elevation_ft = None if use_conservative_ke else float(state["site_elevation_ft"])

        has_grid_kzt = (
            state.get("latitude") is not None
            and state.get("longitude") is not None
            and get_kzt(float(state["latitude"]), float(state["longitude"])) is not None
        )
        k_zt = float(state["k_zt"]) if (state.get("isolated_hill_or_escarpment") or has_grid_kzt) else None

        wind_criteria = build_wind_criteria(
            basic_wind_speed_mph=float(state["basic_wind_speed_mph"]),
            exposure_category=state["exposure_category"],
            risk_category=state["risk_category"],
            enclosure_classification=state["enclosure_classification"],
            elevation_ft=elevation_ft,
            conservative_ke=use_conservative_ke,
            k_zt=k_zt,
            allow_topographic_sheltering=has_grid_kzt,
        )
        wind_output: Dict[str, Any] = {
            "standard": "ASCE 7-22 Chapter 26",
            **wind_criteria,
        }
        if state.get("verification_map_url"):
            wind_output["verification_map_url"] = state["verification_map_url"]

        # 2. Seismic Design Criteria (ASCE 7-22 Chapters 11 & 12 via USGS + aeclib)
        requested_site_class = str(state["site_class"]).upper()
        aeclib_site_class = (
            SeismicSiteClass.D if requested_site_class == "DEFAULT" else SeismicSiteClass(requested_site_class)
        )
        has_usgs_direct = state.get("s_ds") is not None and state.get("s_d1") is not None

        if has_usgs_direct:
            spectrum = calc_design_spectrum(
                site_class=aeclib_site_class,
                edition=AsceEdition.ASCE_7_22,
                s_ds_override=float(state["s_ds"]),
                s_d1_override=float(state["s_d1"]),
            )
            s_ms = float(state["s_ms"]) if state.get("s_ms") is not None else spectrum["s_ms"]
            s_m1 = float(state["s_m1"]) if state.get("s_m1") is not None else spectrum["s_m1"]
            seismic_data_source = "usgs_asce7_22"
        else:
            spectrum = calc_design_spectrum(
                s_s=float(state["s_s"]),
                s_1=float(state["s_1"]),
                site_class=aeclib_site_class,
                edition=AsceEdition.ASCE_7_22,
            )
            s_ms = spectrum["s_ms"]
            s_m1 = spectrum["s_m1"]
            seismic_data_source = "aeclib_two_period_fallback"

        s_s_val = float(state["s_s"]) if state.get("s_s") is not None else None
        s_1_val = float(state["s_1"]) if state.get("s_1") is not None else None
        s_ds_val = spectrum["s_ds"]
        s_d1_val = spectrum["s_d1"]

        ie_res = get_seismic_importance_factor(state["risk_category"])
        sdc_res = get_seismic_design_category(
            s_ds=s_ds_val,
            s_d1=s_d1_val,
            risk_category=state["risk_category"],
            s_1=s_1_val,
        )

        lfrs_enum = LfrsType(state["lfrs_type"])
        lfrs_params = LFRS_PARAMETERS[lfrs_enum]
        t_l_val = (
            float(state["t_l_sec"]) if state.get("t_l_sec") is not None else DEFAULT_LONG_PERIOD_TL_SEC
        )

        seismic_output: Dict[str, Any] = {
            "standard": "ASCE 7-22 Chapters 11 & 12",
            "data_source": seismic_data_source,
            "risk_category": wind_criteria["risk_category"],
            "site_class": requested_site_class,
            "effective_site_class": spectrum["effective_site_class"],
            "importance_factor_ie": ie_res["value"],
            "s_s": s_s_val,
            "s_1": s_1_val,
            "f_a": spectrum["f_a"],
            "f_v": spectrum["f_v"],
            "s_ms": round(s_ms, 4),
            "s_m1": round(s_m1, 4),
            "s_ds": s_ds_val,
            "s_d1": s_d1_val,
            "t_l_sec": t_l_val,
            "pga_m": float(state["pga_m"]) if state.get("pga_m") is not None else None,
            "sdc": sdc_res["sdc"],
            "sdc_from_sds": sdc_res["sdc_from_sds"],
            "sdc_from_sd1": sdc_res["sdc_from_sd1"],
            "lfrs_type": lfrs_enum.value,
            "r_factor": lfrs_params["r"],
            "c_t": lfrs_params["c_t"],
            "x_exponent": lfrs_params["x"],
            "advisories": spectrum["advisories"],
        }
        if state.get("usgs_request_url"):
            seismic_output["usgs_request_url"] = state["usgs_request_url"]

        # 3. Gravity Design Criteria (Dead Loads + IBC 2024 Live Loads via aeclib)
        roof_live_use_enum = LiveLoadUse(state["roof_live_use"])
        roof_ll = get_minimum_live_load(roof_live_use_enum)

        attic_type = str(state["attic_type"])
        attic_use_enum = ATTIC_TYPE_TO_LIVE_USE[attic_type]
        attic_ll_psf = get_minimum_live_load(attic_use_enum)["uniform_psf"] if attic_use_enum is not None else 0.0

        has_elevated_floors = bool(state["has_elevated_floors"])
        if has_elevated_floors:
            floor_live_use_enum = LiveLoadUse(state["floor_live_use"])
            floor_ll = get_minimum_live_load(floor_live_use_enum)
            floor_dead_psf: Optional[float] = float(state["floor_dead_load_psf"])
            floor_live_psf: Optional[float] = floor_ll["uniform_psf"]
            floor_live_use_val: Optional[str] = floor_live_use_enum.value
            floor_system = "elevated_framed"
        else:
            floor_dead_psf = None
            floor_live_psf = None
            floor_live_use_val = None
            floor_system = "slab_on_grade"

        has_garage = bool(state["has_garage"])
        if has_garage:
            garage_ll = get_minimum_live_load(LiveLoadUse.GARAGES_PASSENGER_VEHICLES)
            garage_live_psf: Optional[float] = garage_ll["uniform_psf"]
            garage_conc_lbs: Optional[float] = garage_ll["concentrated_lbs"]
        else:
            garage_live_psf = None
            garage_conc_lbs = None

        gravity_output: Dict[str, Any] = {
            "standard": "IBC 2024 Table 1607.1 / ASCE 7-22 Chapter 4",
            "roof_dead_load_psf": float(state["roof_dead_load_psf"]),
            "roof_live_load_psf": roof_ll["uniform_psf"],
            "roof_live_use": roof_live_use_enum.value,
            "roof_live_reduction_permitted": roof_ll["reduction_permitted"],
            "exterior_wall_dead_load_psf": float(state["exterior_wall_dead_load_psf"]),
            "attic_type": attic_type,
            "attic_live_load_psf": attic_ll_psf,
            "has_elevated_floors": has_elevated_floors,
            "floor_system": floor_system,
            "floor_dead_load_psf": floor_dead_psf,
            "floor_live_load_psf": floor_live_psf,
            "floor_live_use": floor_live_use_val,
            "has_garage": has_garage,
            "garage_live_load_psf": garage_live_psf,
            "garage_concentrated_load_lbs": garage_conc_lbs,
        }

        # 4. Unified SSoT Outputs
        outputs: Dict[str, Any] = {
            "standard": self.standard,
            "location": state["location"],
            "risk_category": wind_criteria["risk_category"],
            "gravity": gravity_output,
            "wind": wind_output,
            "seismic": seismic_output,
        }
        if state.get("latitude") is not None and state.get("longitude") is not None:
            outputs["latitude"] = float(state["latitude"])
            outputs["longitude"] = float(state["longitude"])

        # 5. Derived Provenance & Audit Trace
        derived_fields: Dict[str, ProvenanceField] = {
            "k_d": ProvenanceField(wind_criteria["k_d"], "derived", ref="aeclib.us.structural.wind.get_kd"),
            "k_e": ProvenanceField(wind_criteria["k_e"], "derived", ref="aeclib.us.structural.wind.calc_ke"),
            "gc_pi_pos": ProvenanceField(
                wind_criteria["gc_pi_pos"], "derived", ref="aeclib.us.structural.wind.get_gcpi"
            ),
            "gc_pi_neg": ProvenanceField(
                wind_criteria["gc_pi_neg"], "derived", ref="aeclib.us.structural.wind.get_gcpi"
            ),
            "seismic_importance_factor_ie": ProvenanceField(
                ie_res["value"], "derived", ref="aeclib.us.structural.seismic.get_seismic_importance_factor"
            ),
            "sdc": ProvenanceField(
                sdc_res["sdc"], "derived", ref="aeclib.us.structural.seismic.get_seismic_design_category"
            ),
            "r_factor": ProvenanceField(
                lfrs_params["r"], "derived", ref="aeclib.us.structural.seismic.LFRS_PARAMETERS"
            ),
            "roof_live_load_psf": ProvenanceField(
                roof_ll["uniform_psf"], "derived", ref="aeclib.us.structural.live_loads.get_minimum_live_load"
            ),
            "attic_live_load_psf": ProvenanceField(
                attic_ll_psf, "derived", ref="aeclib.us.structural.live_loads.get_minimum_live_load"
            ),
        }
        if not state.get("isolated_hill_or_escarpment") and not has_grid_kzt:
            derived_fields["k_zt"] = ProvenanceField(
                wind_criteria["k_zt"], "derived", ref="aeclib.us.structural.wind.DEFAULT_K_ZT"
            )
        if not has_usgs_direct:
            derived_fields["s_ds"] = ProvenanceField(
                s_ds_val, "derived", ref="aeclib.us.structural.seismic.calc_design_spectrum"
            )
            derived_fields["s_d1"] = ProvenanceField(
                s_d1_val, "derived", ref="aeclib.us.structural.seismic.calc_design_spectrum"
            )
        if has_elevated_floors and floor_live_psf is not None:
            derived_fields["floor_live_load_psf"] = ProvenanceField(
                floor_live_psf, "derived", ref="aeclib.us.structural.live_loads.get_minimum_live_load"
            )
        if has_garage and garage_live_psf is not None:
            derived_fields["garage_live_load_psf"] = ProvenanceField(
                garage_live_psf, "derived", ref="aeclib.us.structural.live_loads.get_minimum_live_load"
            )

        trace_entries: List[TraceEntry] = [
            TraceEntry(
                step="finalize_design_criteria",
                parameter="k_d",
                value=wind_criteria["k_d"],
                code_ref="aeclib.us.structural.wind.get_kd",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="k_e",
                value=wind_criteria["k_e"],
                code_ref="aeclib.us.structural.wind.calc_ke",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="k_zt",
                value=wind_criteria["k_zt"],
                code_ref="aeclib.us.structural.wind.get_kzt"
                if has_grid_kzt
                else "aeclib.us.structural.wind.build_wind_criteria",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="gc_pi",
                value=f"+{wind_criteria['gc_pi_pos']} / {wind_criteria['gc_pi_neg']}",
                code_ref="aeclib.us.structural.wind.get_gcpi",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="s_ds",
                value=s_ds_val,
                unit="g",
                code_ref="usgs.building_codes.asce7_22"
                if has_usgs_direct
                else "aeclib.us.structural.seismic.calc_design_spectrum",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="s_d1",
                value=s_d1_val,
                unit="g",
                code_ref="usgs.building_codes.asce7_22"
                if has_usgs_direct
                else "aeclib.us.structural.seismic.calc_design_spectrum",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="seismic_importance_factor_ie",
                value=ie_res["value"],
                code_ref="aeclib.us.structural.seismic.get_seismic_importance_factor",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="sdc",
                value=sdc_res["sdc"],
                code_ref="aeclib.us.structural.seismic.get_seismic_design_category",
                note=f"SDS -> {sdc_res['sdc_from_sds']}, SD1 -> {sdc_res['sdc_from_sd1']}",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="lfrs_r_factor",
                value=lfrs_params["r"],
                code_ref="aeclib.us.structural.seismic.LFRS_PARAMETERS",
                note=f"LFRS={lfrs_enum.value}, C_t={lfrs_params['c_t']}, x={lfrs_params['x']}",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="roof_live_load_psf",
                value=roof_ll["uniform_psf"],
                unit="psf",
                code_ref="aeclib.us.structural.live_loads.get_minimum_live_load",
                note=f"use={roof_live_use_enum.value}",
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="attic_live_load_psf",
                value=attic_ll_psf,
                unit="psf",
                code_ref="aeclib.us.structural.live_loads.get_minimum_live_load",
                note=f"attic_type={attic_type}",
            ),
        ]
        if has_elevated_floors and floor_live_psf is not None:
            trace_entries.append(
                TraceEntry(
                    step="finalize_design_criteria",
                    parameter="floor_live_load_psf",
                    value=floor_live_psf,
                    unit="psf",
                    code_ref="aeclib.us.structural.live_loads.get_minimum_live_load",
                    note=f"use={floor_live_use_val}",
                )
            )
        if has_garage and garage_live_psf is not None:
            trace_entries.append(
                TraceEntry(
                    step="finalize_design_criteria",
                    parameter="garage_live_load_psf",
                    value=garage_live_psf,
                    unit="psf",
                    code_ref="aeclib.us.structural.live_loads.get_minimum_live_load",
                    note=f"concentrated={garage_conc_lbs} lbs",
                )
            )

        return ComputeResult(outputs=outputs, fields=derived_fields, trace=trace_entries)
