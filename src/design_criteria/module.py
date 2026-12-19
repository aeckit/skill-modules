from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

try:
    from design_criteria.assemblies import (
        DEFAULT_EXTERIOR_WALL_ASSEMBLY,
        DEFAULT_FLOOR_FRAMING,
        DEFAULT_ROOF_COVERING,
        DEFAULT_ROOF_FRAMING,
        ExteriorWallAssembly,
        FloorFraming,
        RoofCovering,
        RoofFraming,
        estimate_floor_dead_load,
        estimate_roof_dead_load,
        estimate_wall_dead_load,
    )
except ImportError:  # pragma: no cover - fallback when loaded standalone via --modules-dir
    import importlib.util as _importlib_util

    _asm_spec = _importlib_util.spec_from_file_location(
        "_design_criteria_assemblies", Path(__file__).parent / "assemblies.py"
    )
    assert _asm_spec is not None and _asm_spec.loader is not None
    _asm_mod = _importlib_util.module_from_spec(_asm_spec)
    _asm_spec.loader.exec_module(_asm_mod)
    DEFAULT_EXTERIOR_WALL_ASSEMBLY = _asm_mod.DEFAULT_EXTERIOR_WALL_ASSEMBLY
    DEFAULT_FLOOR_FRAMING = _asm_mod.DEFAULT_FLOOR_FRAMING
    DEFAULT_ROOF_COVERING = _asm_mod.DEFAULT_ROOF_COVERING
    DEFAULT_ROOF_FRAMING = _asm_mod.DEFAULT_ROOF_FRAMING
    ExteriorWallAssembly = _asm_mod.ExteriorWallAssembly
    FloorFraming = _asm_mod.FloorFraming
    RoofCovering = _asm_mod.RoofCovering
    RoofFraming = _asm_mod.RoofFraming
    estimate_floor_dead_load = _asm_mod.estimate_floor_dead_load
    estimate_roof_dead_load = _asm_mod.estimate_roof_dead_load
    estimate_wall_dead_load = _asm_mod.estimate_wall_dead_load

# Branch 1: Building occupancy / use -> Risk Category & default live-load categories
BUILDING_TYPE_PRESETS: Dict[str, Dict[str, Any]] = {
    "single_family_dwelling": {
        "risk_category": RiskCategory.II.value,
        "floor_live_use": LiveLoadUse.RESIDENTIAL_OTHER_AREAS.value,
        "roof_live_use": LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
        "label": "One- or two-family dwelling (IRC/IBC R-3)",
    },
    "multifamily": {
        "risk_category": RiskCategory.II.value,
        "floor_live_use": LiveLoadUse.RESIDENTIAL_HOTELS_MULTIFAMILY_PRIVATE.value,
        "roof_live_use": LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
        "label": "Multifamily residential (IBC R-2)",
    },
    "commercial_office": {
        "risk_category": RiskCategory.II.value,
        "floor_live_use": LiveLoadUse.OFFICE_OFFICES.value,
        "roof_live_use": LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
        "label": "Commercial office (IBC B)",
    },
    "assembly": {
        "risk_category": RiskCategory.III.value,
        "floor_live_use": LiveLoadUse.ASSEMBLY_MOVABLE_SEATS.value,
        "roof_live_use": LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
        "label": "Assembly / community facility (>300 occupants)",
    },
    "essential_facility": {
        "risk_category": RiskCategory.IV.value,
        "floor_live_use": LiveLoadUse.OFFICE_OFFICES.value,
        "roof_live_use": LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
        "label": "Essential facility (Risk Category IV)",
    },
    "agricultural_or_storage": {
        "risk_category": RiskCategory.I.value,
        "floor_live_use": LiveLoadUse.STORAGE_LIGHT.value,
        "roof_live_use": LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
        "label": "Low-hazard agricultural / minor storage (Risk Category I)",
    },
}

DEFAULT_BUILDING_TYPE: str = "single_family_dwelling"

# Branch 3: Oahu Risk Category II wind map methodology
OAHU_WIND_METHOD_CHOICES: List[str] = ["effective_wind_speed", "nominal_v_with_kzt"]
DEFAULT_OAHU_WIND_METHOD: str = "effective_wind_speed"

# Branch 2: Windborne debris screening threshold (ASCE 7-22 Sec. 26.2 / 26.12.3)
WINDBORNE_DEBRIS_SPEED_THRESHOLD_MPH: float = 130.0

# Branch 4: NEHRP Site Classes (ASCE 7-22 Table 20.2-1)
GEOTECH_SITE_CLASS_CHOICES: List[str] = ["A", "B", "BC", "C", "CD", "D", "DE", "E", "F"]
ALL_SITE_CLASS_CHOICES: List[str] = ["DEFAULT"] + GEOTECH_SITE_CLASS_CHOICES

ROOF_LIVE_USE_CHOICES: List[str] = [
    LiveLoadUse.ROOFS_ORDINARY_FLAT_PITCHED_CURVED.value,
    LiveLoadUse.ROOFS_GARDENS.value,
    LiveLoadUse.ROOFS_ASSEMBLY.value,
]

FLOOR_LIVE_USE_CHOICES: List[str] = [
    LiveLoadUse.RESIDENTIAL_OTHER_AREAS.value,
    LiveLoadUse.RESIDENTIAL_HABITABLE_ATTICS_SLEEPING.value,
    LiveLoadUse.RESIDENTIAL_HOTELS_MULTIFAMILY_PRIVATE.value,
    LiveLoadUse.OFFICE_OFFICES.value,
    LiveLoadUse.ASSEMBLY_MOVABLE_SEATS.value,
    LiveLoadUse.STORAGE_LIGHT.value,
]

ATTIC_TYPE_TO_LIVE_USE: Dict[str, Optional[LiveLoadUse]] = {
    "none": None,
    "uninhabitable_no_storage": LiveLoadUse.RESIDENTIAL_ONE_TWO_FAMILY_UNINHABITABLE_ATTIC_LOW,
    "uninhabitable_with_storage": LiveLoadUse.RESIDENTIAL_ONE_TWO_FAMILY_UNINHABITABLE_ATTIC_HIGH,
    "habitable": LiveLoadUse.RESIDENTIAL_HABITABLE_ATTICS_SLEEPING,
}

DEFAULT_ATTIC_TYPE: str = "uninhabitable_no_storage"


class DesignCriteriaModule(SkillModule):
    """
    Branching ASCE 7-22 / IBC 2024 Structural Design Criteria skill module.

    Guides the engineer through six core engineering decision branches:
    1. Building occupancy/type -> Risk Category and gravity live-load defaults
    2. Windborne debris opening protection -> Enclosure classification (GC_pi) & safe room advisory
    3. Oahu Risk Category II wind map methodology -> Effective wind speed V_eff (K_zt = 1.0)
       vs. nominal V + K_zt contour map (preventing topographic double-counting)
    4. Geotechnical report availability -> DEFAULT Site Class vs. explicit Site Class (incl. Site Class F
       site-specific S_DS / S_D1 override branch)
    5. Seismic Design Category (SDC) -> Skips LFRS for SDC A; unlocks LFRS & detailing advisories for SDC B-F
    6. Roof, wall, and floor assemblies (plus solar PV) -> Derived dead loads & attic/elevated-floor branches
    """

    name = "design-criteria"
    version = "0.2.0"
    standard = "ASCE 7-22 / IBC 2024"
    description = (
        "Branching ASCE 7-22 / IBC 2024 structural design criteria workflow covering Gravity, Wind "
        "(aeclib + Oahu grids), and Seismic (USGS ASCE 7-22 API + aeclib)."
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

    def sections(self) -> List[SectionSpec]:
        return [
            SectionSpec(
                id="site_and_occupancy",
                title="Site & Occupancy",
                summary="Establish site coordinates, building occupancy type, and ASCE 7 Risk Category.",
                defines=("location", "latitude/longitude", "building_type", "risk_category"),
            ),
            SectionSpec(
                id="seismic",
                title="Seismic Criteria",
                summary="Determine NEHRP Site Class, USGS ASCE 7-22 design spectra, SDC, and LFRS.",
                defines=("site_class", "S_DS / S_D1", "T_L", "I_e", "SDC", "LFRS (R, C_t, x)"),
            ),
            SectionSpec(
                id="wind",
                title="Wind Criteria",
                summary="Establish basic wind speed V, Exposure, K_zt, K_d, K_e, and Enclosure (GC_pi).",
                defines=("V", "Exposure", "K_zt", "K_d", "K_e", "Enclosure / GC_pi"),
            ),
            SectionSpec(
                id="gravity",
                title="Gravity Loads",
                summary="Derive roof, wall, and floor dead loads from assemblies and IBC minimum live loads.",
                defines=("Roof D & L_r", "Exterior Wall D", "Attic L", "Floor D & L", "Garage L"),
            ),
        ]

    def fields(self) -> List[FieldSpec]:
        return [
            # --- Branch 1: Site & Building Profile ---
            FieldSpec(
                name="location",
                field_type="string",
                prompt="Project location (street address, city/state, or 'lat, lon')",
                ssot_paths=("address", "location", "project.address"),
                help_text="Used for Oahu wind grid lookup (aeclib) and USGS ASCE 7-22 seismic lookup.",
            ),
            FieldSpec(
                name="building_type",
                field_type="enum",
                prompt="Building occupancy / use classification",
                choices=list(BUILDING_TYPE_PRESETS.keys()),
                default=DEFAULT_BUILDING_TYPE,
                ref="ASCE 7-22 Table 1.5-1 / IBC Table 1607.1",
                ssot_paths=("building_type", "design_criteria.building_type"),
                help_text="Derives Risk Category (I-IV) and default gravity live-load uses.",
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
                prompt="Building Risk Category (override derived value if needed)",
                choices=[c.value for c in RiskCategory],
                default=DEFAULT_RISK_CATEGORY.value,
                ref="ASCE 7-22 Table 1.5-1",
            ),
            # --- Branch 4 & 5: Geotechnical & Seismic ---
            FieldSpec(
                name="has_geotech_report",
                field_type="bool",
                prompt="Is a site-specific geotechnical report available specifying NEHRP Site Class?",
                default=False,
                ref="ASCE 7-22 Section 11.4.3",
                help_text="No -> uses ASCE 7-22 DEFAULT site class; Yes -> lets you pick Site Class A-F.",
            ),
            FieldSpec(
                name="site_class",
                field_type="enum",
                prompt="NEHRP Soil Site Class from geotechnical report (A, B, BC, C, CD, D, DE, E, or F)",
                choices=ALL_SITE_CLASS_CHOICES,
                ref="ASCE 7-22 Table 20.2-1",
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
                name="s_ds",
                field_type="float",
                prompt="Site-specific design short-period spectral acceleration S_DS (in g)",
                min_value=0.0,
                unit="g",
                ref="ASCE 7-22 Section 11.4.7",
            ),
            FieldSpec(
                name="s_d1",
                field_type="float",
                prompt="Site-specific design 1-second spectral acceleration S_D1 (in g)",
                min_value=0.0,
                unit="g",
                ref="ASCE 7-22 Section 11.4.7",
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
            FieldSpec(
                name="lfrs_type",
                field_type="enum",
                prompt="Primary seismic Lateral Force-Resisting System (LFRS)",
                choices=[c.value for c in LfrsType],
                default=DEFAULT_LFRS_TYPE.value,
                ref="ASCE 7-22 Table 12.2-1",
            ),
            # --- Branch 2 & 3: Wind ---
            FieldSpec(
                name="oahu_wind_method",
                field_type="enum",
                prompt="Oahu Risk Cat II wind map method",
                choices=OAHU_WIND_METHOD_CHOICES,
                default=DEFAULT_OAHU_WIND_METHOD,
                ref="ROH Ch. 16 / ASCE 7-22 Ch. 26",
                help_text="'effective_wind_speed' uses Oahu V_eff grid with K_zt=1.0; 'nominal_v_with_kzt' uses K_zt grid + nominal V.",
            ),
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
                name="openings_protected_windborne_debris",
                field_type="bool",
                prompt="Are glazed openings protected against windborne debris (impact glass or shutters)?",
                default=True,
                ref="ASCE 7-22 Section 26.12.3 / IRC R301.2.1.2",
                help_text="Yes -> Enclosed (GC_pi=+/-0.18); No -> Partially Enclosed (+/-0.55) + Hawaii Safe Room check.",
            ),
            FieldSpec(
                name="enclosure_classification",
                field_type="enum",
                prompt="Building enclosure classification",
                choices=[c.value for c in EnclosureClassification],
                default=DEFAULT_ENCLOSURE_CLASSIFICATION.value,
                ref="ASCE 7-22 Section 26.2 / Table 26.13-1",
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
            # --- Branch 6: Gravity Assemblies & Live Loads ---
            FieldSpec(
                name="roof_covering",
                field_type="enum",
                prompt="Roof covering material (derives roof dead load)",
                choices=[c.value for c in RoofCovering],
                default=DEFAULT_ROOF_COVERING.value,
                ref="IRC 2024 Sec. R301.4 / ASCE 7-22 Table C3.1-1a",
            ),
            FieldSpec(
                name="roof_framing",
                field_type="enum",
                prompt="Roof framing and ceiling assembly (derives roof dead load and attic branch)",
                choices=[c.value for c in RoofFraming],
                default=DEFAULT_ROOF_FRAMING.value,
                ref="IRC 2024 Sec. R301.4 / Ch. 8",
            ),
            FieldSpec(
                name="has_solar_pv",
                field_type="bool",
                prompt="Include future/installed solar PV roof dead load allowance (+3.0 psf)?",
                default=False,
                ref="IRC 2024 Sec. R301.4 / ASCE 7-22 Sec. 3.1.1",
            ),
            FieldSpec(
                name="roof_dead_load_psf",
                field_type="float",
                prompt="Roof assembly dead load D_roof (override derived assembly value if needed)",
                exclusive_min=0.0,
                unit="psf",
                ref="IRC 2024 Sec. R301.4 / ASCE 7-22 Table C3.1-1a",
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
                name="exterior_wall_construction",
                field_type="enum",
                prompt="Exterior wall assembly (derives exterior wall dead load)",
                choices=[c.value for c in ExteriorWallAssembly],
                default=DEFAULT_EXTERIOR_WALL_ASSEMBLY.value,
                ref="IRC 2024 Sec. R301.4 / ASCE 7-22 Table C3.1-1a",
            ),
            FieldSpec(
                name="exterior_wall_dead_load_psf",
                field_type="float",
                prompt="Exterior wall assembly dead load D_wall (override derived assembly value if needed)",
                exclusive_min=0.0,
                unit="psf",
                ref="IRC 2024 Sec. R301.4 / ASCE 7-22 Table C3.1-1a",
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
                name="floor_framing_type",
                field_type="enum",
                prompt="Elevated floor framing assembly (derives floor dead load)",
                choices=[c.value for c in FloorFraming],
                default=DEFAULT_FLOOR_FRAMING.value,
                ref="IRC 2024 Sec. R301.4 / ASCE 7-22 Table C3.1-1a",
            ),
            FieldSpec(
                name="floor_dead_load_psf",
                field_type="float",
                prompt="Elevated floor assembly dead load D_floor (override derived assembly value if needed)",
                exclusive_min=0.0,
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
            # Section 1: Site & Occupancy
            StepSpec(
                id="building_profile",
                title="Site Location & Building Occupancy Profile",
                inputs=["location", "building_type"],
                resolver=self._resolve_site_and_building,
                section="site_and_occupancy",
            ),
            # Section 2: Seismic Criteria
            StepSpec(
                id="geotech_screening",
                title="Geotechnical Report Screening",
                inputs=["has_geotech_report"],
                resolver=self._resolve_geotech_default,
                section="seismic",
            ),
            StepSpec(
                id="seismic_site_class",
                title="Geotechnical NEHRP Site Class",
                inputs=["site_class"],
                depends_on=["geotech_screening"],
                skip_if=lambda s: not s.get("has_geotech_report") and s.get("site_class") is not None,
                section="seismic",
            ),
            StepSpec(
                id="seismic_lookup",
                title="USGS ASCE 7-22 Seismic Ground Motion Lookup",
                inputs=[],
                depends_on=["building_profile", "seismic_site_class"],
                resolver=self._resolve_seismic_usgs,
                section="seismic",
            ),
            StepSpec(
                id="seismic_site_specific",
                title="Site Class F Site-Specific Design Spectral Accelerations",
                inputs=["s_ds", "s_d1", "t_l_sec"],
                depends_on=["seismic_lookup"],
                skip_if=lambda s: str(s.get("site_class", "")).upper() != "F",
                section="seismic",
            ),
            StepSpec(
                id="seismic_manual_fallback",
                title="Manual Seismic Ground Motion Parameters (USGS Fallback)",
                inputs=["s_s", "s_1", "t_l_sec"],
                depends_on=["seismic_lookup"],
                skip_if=lambda s: (s.get("s_ds") is not None and s.get("s_d1") is not None)
                or str(s.get("site_class", "")).upper() == "F",
                section="seismic",
            ),
            StepSpec(
                id="seismic_classify_sdc",
                title="Determine Seismic Design Category (SDC)",
                inputs=[],
                depends_on=["seismic_lookup", "seismic_site_specific", "seismic_manual_fallback"],
                resolver=self._resolve_sdc,
                section="seismic",
            ),
            StepSpec(
                id="seismic_lfrs",
                title="Seismic Lateral Force-Resisting System (LFRS)",
                inputs=["lfrs_type"],
                depends_on=["seismic_classify_sdc"],
                skip_if=lambda s: s.get("sdc") == "A",
                section="seismic",
            ),
            # Section 3: Wind Criteria
            StepSpec(
                id="oahu_wind_method",
                title="Oahu Wind Map Methodology",
                inputs=["oahu_wind_method"],
                depends_on=["building_profile"],
                skip_if=lambda s: not s.get("has_oahu_wind_speed_grid"),
                resolver=self._resolve_oahu_wind_method,
                section="wind",
            ),
            StepSpec(
                id="wind_speed_manual",
                title="Basic Wind Speed",
                inputs=["basic_wind_speed_mph"],
                depends_on=["oahu_wind_method"],
                skip_if=lambda s: s.get("basic_wind_speed_mph") is not None,
                section="wind",
            ),
            StepSpec(
                id="wind_exposure",
                title="Wind Exposure Category",
                inputs=["exposure_category"],
                depends_on=["building_profile"],
                section="wind",
            ),
            StepSpec(
                id="wind_topography",
                title="Wind Topographic Screening",
                inputs=["isolated_hill_or_escarpment"],
                depends_on=["oahu_wind_method"],
                section="wind",
            ),
            StepSpec(
                id="wind_topography_factor",
                title="Site Topographic Factor K_zt",
                inputs=["k_zt"],
                depends_on=["wind_topography"],
                skip_if=lambda s: not s.get("isolated_hill_or_escarpment"),
                section="wind",
            ),
            StepSpec(
                id="wind_opening_protection",
                title="Windborne Debris Opening Protection",
                inputs=["openings_protected_windborne_debris"],
                depends_on=["wind_speed_manual", "wind_exposure"],
                skip_if=lambda s: not self._is_windborne_debris_region(s),
                resolver=self._resolve_enclosure_from_openings,
                section="wind",
            ),
            StepSpec(
                id="wind_enclosure_manual",
                title="Building Enclosure Classification",
                inputs=["enclosure_classification"],
                depends_on=["wind_opening_protection"],
                skip_if=lambda s: s.get("enclosure_classification") is not None,
                section="wind",
            ),
            StepSpec(
                id="wind_elevation",
                title="Ground Elevation Factor Screening",
                inputs=["use_conservative_ke"],
                section="wind",
            ),
            StepSpec(
                id="wind_site_elevation",
                title="Site Ground Elevation",
                inputs=["site_elevation_ft"],
                depends_on=["wind_elevation"],
                skip_if=lambda s: bool(s.get("use_conservative_ke", DEFAULT_CONSERVATIVE_KE)),
                section="wind",
            ),
            # Section 4: Gravity Loads
            StepSpec(
                id="gravity_assemblies",
                title="Gravity Structural Assemblies",
                inputs=[
                    "roof_covering",
                    "roof_framing",
                    "has_solar_pv",
                    "exterior_wall_construction",
                    "has_elevated_floors",
                    "has_garage",
                ],
                resolver=self._resolve_gravity_assemblies,
                section="gravity",
            ),
            StepSpec(
                id="attic_inputs",
                title="Attic Space Classification",
                inputs=["attic_type"],
                depends_on=["gravity_assemblies"],
                skip_if=lambda s: s.get("roof_framing") == "exposed_rafters_vaulted",
                section="gravity",
            ),
            StepSpec(
                id="elevated_floor_inputs",
                title="Elevated Floor Framing & Occupancy",
                inputs=["floor_framing_type", "floor_live_use"],
                depends_on=["building_profile", "gravity_assemblies"],
                skip_if=lambda s: not s.get("has_elevated_floors"),
                resolver=self._resolve_floor_dead_load,
                section="gravity",
            ),
            StepSpec(
                id="finalize_design_criteria",
                title="Assemble & Validate Structural Design Criteria",
                compute=self._compute_design_criteria,
            ),
        ]

    @staticmethod
    def _is_windborne_debris_region(state: Dict[str, Any]) -> bool:
        if state.get("in_oahu_grid"):
            return True
        speed = state.get("basic_wind_speed_mph")
        return speed is not None and float(speed) >= WINDBORNE_DEBRIS_SPEED_THRESHOLD_MPH

    def _resolve_site_and_building(self, state: Dict[str, Any]) -> ResolverResult:
        location = str(state["location"])
        building_type = str(state["building_type"])
        preset = BUILDING_TYPE_PRESETS[building_type]

        resolved_fields: Dict[str, ProvenanceField] = {}
        trace_entries: List[TraceEntry] = []

        # Branch 1: Derive Risk Category and live-load category defaults from building_type
        if state.get("risk_category") is None:
            resolved_fields["risk_category"] = ProvenanceField(
                value=preset["risk_category"],
                source="derived",
                ref="ASCE 7-22 Table 1.5-1",
                notes=f"Derived from building_type={building_type} ({preset['label']})",
            )
            trace_entries.append(
                TraceEntry(
                    step="building_profile",
                    parameter="risk_category",
                    value=preset["risk_category"],
                    code_ref="ASCE 7-22 Table 1.5-1",
                    source="derived",
                    note=f"building_type={building_type}",
                )
            )
        if state.get("roof_live_use") is None:
            resolved_fields["roof_live_use"] = ProvenanceField(
                value=preset["roof_live_use"],
                source="derived",
                ref="IBC 2024 Table 1607.1",
            )
        if state.get("floor_live_use") is None:
            resolved_fields["floor_live_use"] = ProvenanceField(
                value=preset["floor_live_use"],
                source="derived",
                ref="IBC 2024 Table 1607.1",
            )

        effective_risk_cat = str(state.get("risk_category") or preset["risk_category"])

        # Geocode / parse coordinates
        coords: Optional[Tuple[float, float]] = None
        if state.get("latitude") is not None and state.get("longitude") is not None:
            coords = (float(state["latitude"]), float(state["longitude"]))
        else:
            coords = parse_lat_lon(location)
            if coords is None:
                coords = self.geocoder(location)

        if coords is None:
            resolved_fields["in_oahu_grid"] = ProvenanceField(False, "derived", ref="geocoded")
            resolved_fields["has_oahu_wind_speed_grid"] = ProvenanceField(False, "derived", ref="geocoded")
            return ResolverResult(fields=resolved_fields, trace=trace_entries)

        lat, lon = coords
        resolved_fields["latitude"] = ProvenanceField(round(lat, 6), "lookup_cached", ref="geocoded")
        resolved_fields["longitude"] = ProvenanceField(round(lon, 6), "lookup_cached", ref="geocoded")

        kzt_val = get_kzt(lat, lon)
        exp_val = get_exposure_category(lat, lon)
        v_eff_val: Optional[float] = None
        try:
            v_eff_val = get_basic_wind_speed(lat, lon, risk_category=effective_risk_cat)
        except ValueError:
            v_eff_val = None

        in_oahu = kzt_val is not None or exp_val is not None or v_eff_val is not None
        has_oahu_v_grid = v_eff_val is not None
        map_url = build_verification_map_url(lat, lon, location)

        resolved_fields["in_oahu_grid"] = ProvenanceField(in_oahu, "lookup_cached", ref="aeclib.us.structural.wind")
        resolved_fields["has_oahu_wind_speed_grid"] = ProvenanceField(
            has_oahu_v_grid, "lookup_cached", ref="aeclib.us.structural.wind.get_basic_wind_speed"
        )

        if kzt_val is not None:
            resolved_fields["grid_k_zt"] = ProvenanceField(
                value=kzt_val,
                source="lookup_cached",
                ref="aeclib.us.structural.wind.get_kzt",
            )
            # For non-Risk-II Oahu sites (no V_eff grid), populate K_zt directly from kzt_grid.png.
            # For Risk-II Oahu sites, oahu_wind_method decides between V_eff (K_zt=1.0) vs nominal V + K_zt.
            if not has_oahu_v_grid:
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
                        step="building_profile",
                        parameter="k_zt",
                        value=kzt_val,
                        code_ref="aeclib.us.structural.wind.get_kzt",
                        source="lookup_cached",
                        note=note,
                    )
                )

        if v_eff_val is not None:
            resolved_fields["grid_v_eff_mph"] = ProvenanceField(
                value=v_eff_val,
                source="lookup_cached",
                ref="aeclib.us.structural.wind.get_basic_wind_speed",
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
                    step="building_profile",
                    parameter="exposure_category",
                    value=exp_val.value,
                    code_ref="aeclib.us.structural.wind.get_exposure_category",
                    source="lookup_cached",
                    note=f"Verify map exhibit: {map_url}",
                )
            )

        if in_oahu:
            resolved_fields["verification_map_url"] = ProvenanceField(
                value=map_url,
                source="lookup_cached",
                ref="wind-criteria-tools",
            )

        return ResolverResult(fields=resolved_fields, trace=trace_entries)

    def _resolve_geotech_default(self, state: Dict[str, Any]) -> ResolverResult:
        if state.get("has_geotech_report"):
            return ResolverResult()
        if state.get("site_class") is not None:
            return ResolverResult()
        return ResolverResult(
            fields={
                "site_class": ProvenanceField(
                    value="DEFAULT",
                    source="derived",
                    ref="ASCE 7-22 Section 11.4.3",
                    notes="No geotechnical report provided; defaulting to ASCE 7-22 DEFAULT site class.",
                )
            },
            trace=[
                TraceEntry(
                    step="geotech_screening",
                    parameter="site_class",
                    value="DEFAULT",
                    code_ref="ASCE 7-22 Section 11.4.3",
                    source="derived",
                    note="No geotechnical report provided",
                )
            ],
        )

    def _resolve_seismic_usgs(self, state: Dict[str, Any]) -> ResolverResult:
        lat = state.get("latitude")
        lon = state.get("longitude")
        site_class = str(state.get("site_class") or "DEFAULT").upper()
        if lat is None or lon is None or site_class == "F":
            return ResolverResult()

        risk_category = str(state["risk_category"])
        location = str(state.get("location") or "Project")

        usgs = self.usgs_fetcher(float(lat), float(lon), risk_category, site_class, location)
        if not usgs:
            return ResolverResult()

        ref = "usgs.building_codes.asce7_22"
        url = str(usgs.get("request_url") or "")
        resolved_fields: Dict[str, ProvenanceField] = {}
        trace_entries: List[TraceEntry] = []

        for key, unit in [
            ("s_s", "g"),
            ("s_1", "g"),
            ("s_ms", "g"),
            ("s_m1", "g"),
            ("s_ds", "g"),
            ("s_d1", "g"),
            ("t_l_sec", "s"),
            ("pga_m", "g"),
        ]:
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

    def _resolve_sdc(self, state: Dict[str, Any]) -> ResolverResult:
        requested_site_class = str(state["site_class"]).upper()
        aeclib_site_class = (
            SeismicSiteClass.D if requested_site_class == "DEFAULT" else SeismicSiteClass(requested_site_class)
        )
        has_direct = state.get("s_ds") is not None and state.get("s_d1") is not None

        if has_direct:
            s_ds_val = float(state["s_ds"])
            s_d1_val = float(state["s_d1"])
        else:
            spectrum = calc_design_spectrum(
                s_s=float(state["s_s"]),
                s_1=float(state["s_1"]),
                site_class=aeclib_site_class,
                edition=AsceEdition.ASCE_7_22,
            )
            s_ds_val = spectrum["s_ds"]
            s_d1_val = spectrum["s_d1"]

        s_1_val = float(state["s_1"]) if state.get("s_1") is not None else None
        sdc_res = get_seismic_design_category(
            s_ds=s_ds_val,
            s_d1=s_d1_val,
            risk_category=state["risk_category"],
            s_1=s_1_val,
        )
        sdc = sdc_res["sdc"]
        return ResolverResult(
            fields={
                "sdc": ProvenanceField(
                    value=sdc,
                    source="derived",
                    ref="aeclib.us.structural.seismic.get_seismic_design_category",
                    notes=f"SDS -> {sdc_res['sdc_from_sds']}, SD1 -> {sdc_res['sdc_from_sd1']}",
                )
            },
            trace=[
                TraceEntry(
                    step="seismic_classify_sdc",
                    parameter="sdc",
                    value=sdc,
                    code_ref="aeclib.us.structural.seismic.get_seismic_design_category",
                    source="derived",
                    note=f"SDS -> {sdc_res['sdc_from_sds']}, SD1 -> {sdc_res['sdc_from_sd1']}",
                )
            ],
        )

    def _resolve_oahu_wind_method(self, state: Dict[str, Any]) -> ResolverResult:
        method = str(state["oahu_wind_method"])
        map_url = str(state.get("verification_map_url") or "")
        grid_v_eff = state.get("grid_v_eff_mph")
        grid_k_zt = state.get("grid_k_zt")

        resolved_fields: Dict[str, ProvenanceField] = {}
        trace_entries: List[TraceEntry] = []

        if method == "effective_wind_speed" and grid_v_eff is not None:
            v_val = float(grid_v_eff)
            v_note = f"Honolulu Risk Category II effective wind speed map (topography embedded); verify: {map_url}"
            kzt_note = (
                f"Set to 1.0 because topography is embedded in Honolulu V_eff ({v_val} mph); "
                f"standalone Oahu K_zt contour is {grid_k_zt}."
                if grid_k_zt is not None
                else "Set to 1.0 because topography is embedded in Honolulu V_eff map."
            )
            if state.get("basic_wind_speed_mph") is None:
                resolved_fields["basic_wind_speed_mph"] = ProvenanceField(
                    value=v_val,
                    source="lookup_cached",
                    ref="aeclib.us.structural.wind.get_basic_wind_speed",
                    notes=v_note,
                )
                trace_entries.append(
                    TraceEntry(
                        step="oahu_wind_method",
                        parameter="basic_wind_speed_mph",
                        value=v_val,
                        unit="mph",
                        code_ref="aeclib.us.structural.wind.get_basic_wind_speed",
                        source="lookup_cached",
                        note=v_note,
                    )
                )
            if state.get("k_zt") is None:
                resolved_fields["k_zt"] = ProvenanceField(
                    value=1.0,
                    source="derived",
                    ref="ROH Ch. 16 Effective Wind Speed Map",
                    notes=kzt_note,
                )
                trace_entries.append(
                    TraceEntry(
                        step="oahu_wind_method",
                        parameter="k_zt",
                        value=1.0,
                        code_ref="ROH Ch. 16 Effective Wind Speed Map",
                        source="derived",
                        note=kzt_note,
                    )
                )
            resolved_fields["isolated_hill_or_escarpment"] = ProvenanceField(
                value=False,
                source="derived",
                ref="ROH Ch. 16 Effective Wind Speed Map",
                notes="Topographic speedup captured in V_eff.",
            )
        elif method == "nominal_v_with_kzt" and grid_k_zt is not None:
            k_val = float(grid_k_zt)
            note = (
                "Sheltered valley contour (< 1.0); confirm local code cycle vs. Appendix W effective V maps"
                if k_val < 1.0
                else f"Verify map exhibit: {map_url}"
            )
            if state.get("k_zt") is None:
                resolved_fields["k_zt"] = ProvenanceField(
                    value=k_val,
                    source="lookup_cached",
                    ref="aeclib.us.structural.wind.get_kzt",
                    notes=note,
                )
                trace_entries.append(
                    TraceEntry(
                        step="oahu_wind_method",
                        parameter="k_zt",
                        value=k_val,
                        code_ref="aeclib.us.structural.wind.get_kzt",
                        source="lookup_cached",
                        note=note,
                    )
                )
            resolved_fields["isolated_hill_or_escarpment"] = ProvenanceField(
                value=bool(k_val != 1.0),
                source="lookup_cached",
                ref="aeclib.us.structural.wind.get_kzt",
            )

        return ResolverResult(fields=resolved_fields, trace=trace_entries)

    def _resolve_enclosure_from_openings(self, state: Dict[str, Any]) -> ResolverResult:
        if state.get("enclosure_classification") is not None:
            return ResolverResult()
        protected = bool(state["openings_protected_windborne_debris"])
        if protected:
            enclosure = EnclosureClassification.ENCLOSED.value
            note = "Glazed openings protected per ASCE 7-22 Sec. 26.12.3 / IRC R301.2.1.2."
        else:
            enclosure = EnclosureClassification.PARTIALLY_ENCLOSED.value
            note = (
                "Unprotected openings in windborne debris region -> partially_enclosed (GC_pi = +/-0.55); "
                "check Hawaii Residential Safe Room requirement (ROH R301.2.1.2 Exception 2)."
            )
        return ResolverResult(
            fields={
                "enclosure_classification": ProvenanceField(
                    value=enclosure,
                    source="derived",
                    ref="ASCE 7-22 Section 26.12.3",
                    notes=note,
                )
            },
            trace=[
                TraceEntry(
                    step="wind_opening_protection",
                    parameter="enclosure_classification",
                    value=enclosure,
                    code_ref="ASCE 7-22 Section 26.12.3",
                    source="derived",
                    note=note,
                )
            ],
        )

    def _resolve_gravity_assemblies(self, state: Dict[str, Any]) -> ResolverResult:
        covering = str(state["roof_covering"])
        framing = str(state["roof_framing"])
        has_solar = bool(state["has_solar_pv"])
        wall_type = str(state["exterior_wall_construction"])

        resolved_fields: Dict[str, ProvenanceField] = {}
        trace_entries: List[TraceEntry] = []

        roof_res = estimate_roof_dead_load(
            roof_covering=covering,
            roof_framing=framing,
            has_solar_pv=has_solar,
        )
        roof_dl = float(roof_res["psf"])
        roof_note = (
            f"{covering} ({roof_res['roof_covering_psf']}) + {framing} ({roof_res['roof_framing_psf']})"
            + (f" + solar_pv ({roof_res['solar_pv_psf']})" if has_solar else "")
            + f" [{'; '.join(roof_res['code_refs'])}]"
        )

        if state.get("roof_dead_load_psf") is None:
            resolved_fields["roof_dead_load_psf"] = ProvenanceField(
                value=roof_dl,
                source="derived",
                ref="aeclib.us.structural.dead_loads.sum_dead_loads",
                notes=roof_note,
            )
            trace_entries.append(
                TraceEntry(
                    step="gravity_assemblies",
                    parameter="roof_dead_load_psf",
                    value=roof_dl,
                    unit="psf",
                    code_ref="aeclib.us.structural.dead_loads.sum_dead_loads",
                    source="derived",
                    note=roof_note,
                )
            )

        wall_res = estimate_wall_dead_load(wall_type)
        wall_dl = float(wall_res["psf"])
        wall_note = f"{wall_type} [{'; '.join(wall_res['code_refs'])}]"
        if state.get("exterior_wall_dead_load_psf") is None:
            resolved_fields["exterior_wall_dead_load_psf"] = ProvenanceField(
                value=wall_dl,
                source="derived",
                ref="aeclib.us.structural.dead_loads.sum_dead_loads",
                notes=wall_note,
            )
            trace_entries.append(
                TraceEntry(
                    step="gravity_assemblies",
                    parameter="exterior_wall_dead_load_psf",
                    value=wall_dl,
                    unit="psf",
                    code_ref="aeclib.us.structural.dead_loads.sum_dead_loads",
                    source="derived",
                    note=wall_note,
                )
            )

        if framing == RoofFraming.EXPOSED_RAFTERS_VAULTED.value and state.get("attic_type") is None:
            resolved_fields["attic_type"] = ProvenanceField(
                value="none",
                source="derived",
                ref="IBC 2024 Table 1607.1",
                notes="Exposed vaulted rafters have no attic space.",
            )

        return ResolverResult(fields=resolved_fields, trace=trace_entries)

    def _resolve_floor_dead_load(self, state: Dict[str, Any]) -> ResolverResult:
        if state.get("floor_dead_load_psf") is not None:
            return ResolverResult()
        floor_type = str(state["floor_framing_type"])
        floor_res = estimate_floor_dead_load(floor_type)
        floor_dl = float(floor_res["psf"])
        floor_note = f"{floor_type} [{'; '.join(floor_res['code_refs'])}]"
        return ResolverResult(
            fields={
                "floor_dead_load_psf": ProvenanceField(
                    value=floor_dl,
                    source="derived",
                    ref="aeclib.us.structural.dead_loads.sum_dead_loads",
                    notes=floor_note,
                )
            },
            trace=[
                TraceEntry(
                    step="elevated_floor_inputs",
                    parameter="floor_dead_load_psf",
                    value=floor_dl,
                    unit="psf",
                    code_ref="aeclib.us.structural.dead_loads.sum_dead_loads",
                    source="derived",
                    note=floor_note,
                )
            ],
        )

    def _compute_design_criteria(self, state: Dict[str, Any]) -> ComputeResult:
        # 1. Wind Design Criteria (ASCE 7-22 Chapter 26 via aeclib)
        use_conservative_ke = bool(state["use_conservative_ke"])
        elevation_ft = None if use_conservative_ke else float(state["site_elevation_ft"])

        has_grid_kzt = (
            state.get("latitude") is not None
            and state.get("longitude") is not None
            and get_kzt(float(state["latitude"]), float(state["longitude"])) is not None
        )
        uses_oahu_v_eff = bool(state.get("has_oahu_wind_speed_grid")) and (
            state.get("oahu_wind_method") == "effective_wind_speed"
        )
        allow_sheltering = has_grid_kzt and not uses_oahu_v_eff
        k_zt = float(state["k_zt"]) if (state.get("isolated_hill_or_escarpment") or has_grid_kzt) else None

        wind_criteria = build_wind_criteria(
            basic_wind_speed_mph=float(state["basic_wind_speed_mph"]),
            exposure_category=state["exposure_category"],
            risk_category=state["risk_category"],
            enclosure_classification=state["enclosure_classification"],
            elevation_ft=elevation_ft,
            conservative_ke=use_conservative_ke,
            k_zt=k_zt,
            allow_topographic_sheltering=allow_sheltering,
        )

        wind_advisories: List[Dict[str, str]] = []
        wdr_region = self._is_windborne_debris_region(state)
        if wdr_region and state.get("openings_protected_windborne_debris") is False:
            wind_advisories.append(
                {
                    "code": "windborne_debris_unprotected_openings",
                    "severity": "warning",
                    "message": (
                        "Unprotected openings in a windborne debris region require partially enclosed design "
                        "(GC_pi = +/-0.55). For Hawaii R-3 dwellings, verify the Residential Safe Room "
                        "requirement (ROH R301.2.1.2 Exception 2)."
                    ),
                }
            )
        if uses_oahu_v_eff and state.get("grid_k_zt") is not None:
            wind_advisories.append(
                {
                    "code": "oahu_effective_wind_speed_kzt_unity",
                    "severity": "info",
                    "message": (
                        f"Using Honolulu Risk Cat II effective wind speed ({wind_criteria['basic_wind_speed_mph']} mph) "
                        f"with K_zt = 1.0 to avoid double-counting topography (standalone K_zt grid = {state['grid_k_zt']})."
                    ),
                }
            )

        wind_output: Dict[str, Any] = {
            "standard": "ASCE 7-22 Chapter 26",
            **wind_criteria,
            "windborne_debris_region": wdr_region,
            "openings_protected_windborne_debris": state.get("openings_protected_windborne_debris"),
            "oahu_wind_method": state.get("oahu_wind_method"),
            "advisories": wind_advisories,
        }
        if state.get("verification_map_url"):
            wind_output["verification_map_url"] = state["verification_map_url"]

        # 2. Seismic Design Criteria (ASCE 7-22 Chapters 11 & 12 via USGS + aeclib)
        requested_site_class = str(state["site_class"]).upper()
        aeclib_site_class = (
            SeismicSiteClass.D if requested_site_class == "DEFAULT" else SeismicSiteClass(requested_site_class)
        )
        has_direct = state.get("s_ds") is not None and state.get("s_d1") is not None

        if has_direct:
            spectrum = calc_design_spectrum(
                site_class=aeclib_site_class,
                edition=AsceEdition.ASCE_7_22,
                s_ds_override=float(state["s_ds"]),
                s_d1_override=float(state["s_d1"]),
            )
            s_ms = float(state["s_ms"]) if state.get("s_ms") is not None else spectrum["s_ms"]
            s_m1 = float(state["s_m1"]) if state.get("s_m1") is not None else spectrum["s_m1"]
            seismic_data_source = (
                "site_specific_geotech" if requested_site_class == "F" else "usgs_asce7_22"
            )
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
        sdc = sdc_res["sdc"]

        seismic_advisories: List[Dict[str, str]] = list(spectrum["advisories"])
        if sdc == "A":
            lfrs_type_val: Optional[str] = None
            r_factor_val: Optional[float] = None
            c_t_val: Optional[float] = None
            x_exp_val: Optional[float] = None
            seismic_advisories.append(
                {
                    "code": "sdc_a_minimal_seismic",
                    "severity": "info",
                    "message": (
                        "SDC A requires only ASCE 7-22 Section 1.4 structural integrity / minimum lateral "
                        "force (1% dead load); full LFRS R-factor selection is exempt."
                    ),
                }
            )
        else:
            lfrs_enum = LfrsType(state["lfrs_type"])
            lfrs_params = LFRS_PARAMETERS[lfrs_enum]
            lfrs_type_val = lfrs_enum.value
            r_factor_val = lfrs_params["r"]
            c_t_val = lfrs_params["c_t"]
            x_exp_val = lfrs_params["x"]
            if sdc in {"D", "E", "F"}:
                seismic_advisories.append(
                    {
                        "code": "sdc_high_seismic_detailing",
                        "severity": "warning",
                        "message": (
                            f"SDC {sdc} triggered (S_DS={s_ds_val}g, S_D1={s_d1_val}g): apply ASCE 7-22 "
                            "SDC D+ seismic detailing, redundancy factor (rho), and Table 12.2-1 system limits."
                        ),
                    }
                )

        t_l_val = (
            float(state["t_l_sec"]) if state.get("t_l_sec") is not None else DEFAULT_LONG_PERIOD_TL_SEC
        )

        seismic_output: Dict[str, Any] = {
            "standard": "ASCE 7-22 Chapters 11 & 12",
            "data_source": seismic_data_source,
            "risk_category": wind_criteria["risk_category"],
            "has_geotech_report": bool(state["has_geotech_report"]),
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
            "sdc": sdc,
            "sdc_from_sds": sdc_res["sdc_from_sds"],
            "sdc_from_sd1": sdc_res["sdc_from_sd1"],
            "lfrs_type": lfrs_type_val,
            "r_factor": r_factor_val,
            "c_t": c_t_val,
            "x_exponent": x_exp_val,
            "advisories": seismic_advisories,
        }
        if state.get("usgs_request_url"):
            seismic_output["usgs_request_url"] = state["usgs_request_url"]

        # 3. Gravity Design Criteria (Assembly-Derived Dead Loads + IBC 2024 Live Loads via aeclib)
        roof_live_use_enum = LiveLoadUse(state["roof_live_use"])
        roof_ll = get_minimum_live_load(roof_live_use_enum)

        attic_type = str(state["attic_type"])
        attic_use_enum = ATTIC_TYPE_TO_LIVE_USE[attic_type]
        attic_ll_psf = get_minimum_live_load(attic_use_enum)["uniform_psf"] if attic_use_enum is not None else 0.0

        has_elevated_floors = bool(state["has_elevated_floors"])
        if has_elevated_floors:
            floor_live_use_enum = LiveLoadUse(state["floor_live_use"])
            floor_ll = get_minimum_live_load(floor_live_use_enum)
            floor_framing_val: Optional[str] = str(state["floor_framing_type"])
            floor_dead_psf: Optional[float] = float(state["floor_dead_load_psf"])
            floor_live_psf: Optional[float] = floor_ll["uniform_psf"]
            floor_live_use_val: Optional[str] = floor_live_use_enum.value
            floor_system = "elevated_framed"
        else:
            floor_framing_val = None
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
            "standard": "IRC 2024 Sec. R301.4 / IBC 2024 Table 1607.1 / ASCE 7-22 Table C3.1-1a",
            "roof_covering": state["roof_covering"],
            "roof_framing": state["roof_framing"],
            "has_solar_pv": bool(state["has_solar_pv"]),
            "roof_dead_load_psf": float(state["roof_dead_load_psf"]),
            "roof_live_load_psf": roof_ll["uniform_psf"],
            "roof_live_use": roof_live_use_enum.value,
            "roof_live_reduction_permitted": roof_ll["reduction_permitted"],
            "exterior_wall_construction": state["exterior_wall_construction"],
            "exterior_wall_dead_load_psf": float(state["exterior_wall_dead_load_psf"]),
            "attic_type": attic_type,
            "attic_live_load_psf": attic_ll_psf,
            "has_elevated_floors": has_elevated_floors,
            "floor_system": floor_system,
            "floor_framing_type": floor_framing_val,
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
            "building_type": state["building_type"],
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
            "roof_live_load_psf": ProvenanceField(
                roof_ll["uniform_psf"], "derived", ref="aeclib.us.structural.live_loads.get_minimum_live_load"
            ),
            "attic_live_load_psf": ProvenanceField(
                attic_ll_psf, "derived", ref="aeclib.us.structural.live_loads.get_minimum_live_load"
            ),
        }
        if r_factor_val is not None:
            derived_fields["r_factor"] = ProvenanceField(
                r_factor_val, "derived", ref="aeclib.us.structural.seismic.LFRS_PARAMETERS"
            )
        if not state.get("isolated_hill_or_escarpment") and not has_grid_kzt:
            derived_fields["k_zt"] = ProvenanceField(
                wind_criteria["k_zt"], "derived", ref="aeclib.us.structural.wind.DEFAULT_K_ZT"
            )
        if not has_direct:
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
                code_ref="ROH Ch. 16 Effective Wind Speed Map"
                if uses_oahu_v_eff
                else (
                    "aeclib.us.structural.wind.get_kzt"
                    if has_grid_kzt
                    else "aeclib.us.structural.wind.build_wind_criteria"
                ),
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
                code_ref=seismic_data_source,
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="s_d1",
                value=s_d1_val,
                unit="g",
                code_ref=seismic_data_source,
            ),
            TraceEntry(
                step="finalize_design_criteria",
                parameter="seismic_importance_factor_ie",
                value=ie_res["value"],
                code_ref="aeclib.us.structural.seismic.get_seismic_importance_factor",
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
        if r_factor_val is not None:
            trace_entries.append(
                TraceEntry(
                    step="finalize_design_criteria",
                    parameter="lfrs_r_factor",
                    value=r_factor_val,
                    code_ref="aeclib.us.structural.seismic.LFRS_PARAMETERS",
                    note=f"LFRS={lfrs_type_val}, C_t={c_t_val}, x={x_exp_val}",
                )
            )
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
