from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from aeckit.runtime import (
    ComputeResult,
    FieldSpec,
    ProvenanceField,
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
)


class WindCriteriaModule(SkillModule):
    """
    TurboTax-style skill module orchestrating ASCE 7-22 Chapter 26 wind criteria functions in aeclib.

    Contains only step ordering, user prompts, and branching; all building-code math,
    defaults, and validation live in aeclib.
    """

    name = "wind-criteria"
    version = "0.1.0"
    standard = "ASCE 7-22 Chapter 26"
    description = "Collect and validate site wind design criteria using aeclib."
    ssot_key = "wind_criteria"
    skill_path = Path(__file__).parent / "SKILL.md"

    def fields(self) -> List[FieldSpec]:
        return [
            FieldSpec(
                name="location",
                field_type="string",
                prompt="Project location (city/state or address)",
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
                id="site_and_wind_speed",
                title="Site Location, Basic Wind Speed & Risk Category",
                inputs=["location", "basic_wind_speed_mph", "risk_category"],
            ),
            StepSpec(
                id="exposure",
                title="Exposure Category",
                inputs=["exposure_category"],
            ),
            StepSpec(
                id="topography",
                title="Topographic Screening",
                inputs=["isolated_hill_or_escarpment"],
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

    def _compute_criteria(self, state: Dict[str, Any]) -> ComputeResult:
        use_conservative_ke = bool(state["use_conservative_ke"])
        elevation_ft = None if use_conservative_ke else float(state["site_elevation_ft"])
        k_zt = float(state["k_zt"]) if state.get("isolated_hill_or_escarpment") else None

        # Delegate all building-code defaults, bounds, and factor calculations to aeclib
        criteria = build_wind_criteria(
            basic_wind_speed_mph=float(state["basic_wind_speed_mph"]),
            exposure_category=state["exposure_category"],
            risk_category=state["risk_category"],
            enclosure_classification=state["enclosure_classification"],
            elevation_ft=elevation_ft,
            conservative_ke=use_conservative_ke,
            k_zt=k_zt,
        )

        outputs: Dict[str, Any] = {
            "standard": self.standard,
            "location": state["location"],
            **criteria,
        }

        derived_fields: Dict[str, ProvenanceField] = {
            "k_d": ProvenanceField(criteria["k_d"], "derived", ref="aeclib.us.structural.wind.get_kd"),
            "k_e": ProvenanceField(criteria["k_e"], "derived", ref="aeclib.us.structural.wind.calc_ke"),
            "gc_pi_pos": ProvenanceField(criteria["gc_pi_pos"], "derived", ref="aeclib.us.structural.wind.get_gcpi"),
            "gc_pi_neg": ProvenanceField(criteria["gc_pi_neg"], "derived", ref="aeclib.us.structural.wind.get_gcpi"),
        }
        if not state.get("isolated_hill_or_escarpment"):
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
                code_ref="aeclib.us.structural.wind.build_wind_criteria",
            ),
            TraceEntry(
                step="finalize_criteria",
                parameter="gc_pi",
                value=f"+{criteria['gc_pi_pos']} / {criteria['gc_pi_neg']}",
                code_ref="aeclib.us.structural.wind.get_gcpi",
            ),
        ]

        return ComputeResult(outputs=outputs, fields=derived_fields, trace=trace_entries)
