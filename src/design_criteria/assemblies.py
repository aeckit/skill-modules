from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List

from aeclib.us.structural.dead_loads import DeadLoadMaterial, sum_dead_loads

SOLAR_PV_ALLOWANCE_PSF: float = 3.0


class RoofCovering(str, Enum):
    """Application-level residential roof covering presets."""

    STANDING_SEAM_METAL = "standing_seam_metal"
    ASPHALT_SHINGLE = "asphalt_shingle"
    MEMBRANE_FLAT = "membrane_flat"
    CLAY_OR_CONCRETE_TILE = "clay_or_concrete_tile"


class RoofFraming(str, Enum):
    """Application-level residential roof framing and ceiling presets."""

    PREFAB_TRUSSES_WITH_CEILING = "prefab_trusses_with_ceiling"
    CONVENTIONAL_RAFTERS_WITH_CEILING = "conventional_rafters_with_ceiling"
    EXPOSED_RAFTERS_VAULTED = "exposed_rafters_vaulted"


class ExteriorWallAssembly(str, Enum):
    """Application-level residential exterior wall assembly presets."""

    WOOD_FRAME_SIDING_OR_EFS = "wood_frame_siding_or_efs"
    WOOD_FRAME_STUCCO = "wood_frame_stucco"
    CMU_MASONRY = "cmu_masonry"


class FloorFraming(str, Enum):
    """Application-level elevated framed floor presets."""

    WOOD_JOIST_OR_TRUSS = "wood_joist_or_truss"
    WOOD_WITH_LIGHTWEIGHT_CONCRETE = "wood_with_lightweight_concrete"
    CONCRETE_SLAB = "concrete_slab"


DEFAULT_ROOF_COVERING = RoofCovering.STANDING_SEAM_METAL
DEFAULT_ROOF_FRAMING = RoofFraming.PREFAB_TRUSSES_WITH_CEILING
DEFAULT_EXTERIOR_WALL_ASSEMBLY = ExteriorWallAssembly.WOOD_FRAME_SIDING_OR_EFS
DEFAULT_FLOOR_FRAMING = FloorFraming.WOOD_JOIST_OR_TRUSS

_ROOF_COVERING_LAYERS: Dict[RoofCovering, List[Dict[str, Any]]] = {
    RoofCovering.STANDING_SEAM_METAL: [
        {"material": DeadLoadMaterial.CORRUGATED_METAL_SHEET, "label": "standing_seam_metal"},
    ],
    RoofCovering.ASPHALT_SHINGLE: [
        {"material": DeadLoadMaterial.ASPHALT_SHINGLES, "label": "asphalt_shingles"},
        {"material": DeadLoadMaterial.COMPOSITION_3_PLY_READY_ROOFING, "label": "roofing_underlayment"},
    ],
    RoofCovering.MEMBRANE_FLAT: [
        {"material": DeadLoadMaterial.SINGLE_PLY_MEMBRANE, "label": "single_ply_membrane"},
        {
            "material": DeadLoadMaterial.INSULATION_FIBERBOARD_PER_IN,
            "thickness_in": 2.0,
            "label": "roof_coverboard_insulation_2in",
        },
        {
            "label": "adhesives_and_flashings",
            "psf": 0.3,
            "code_ref": "IRC 2024 Sec. R301.4 (actual/misc allowance)",
        },
    ],
    RoofCovering.CLAY_OR_CONCRETE_TILE: [
        {"material": DeadLoadMaterial.CLAY_TILE_LUDOWICI, "label": "clay_or_concrete_tile"},
    ],
}

_ROOF_FRAMING_LAYERS: Dict[RoofFraming, List[Dict[str, Any]]] = {
    RoofFraming.PREFAB_TRUSSES_WITH_CEILING: [
        {"material": DeadLoadMaterial.PLYWOOD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "roof_sheathing_5_8in"},
        {"material": DeadLoadMaterial.GYPSUM_BOARD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "ceiling_gypsum_5_8in"},
        {"material": DeadLoadMaterial.MECHANICAL_DUCT_ALLOWANCE, "label": "mep_duct_allowance"},
        {
            "label": "prefab_wood_trusses_insulation_misc",
            "psf": 4.25,
            "code_ref": "IRC 2024 Sec. R301.4 (truss & insulation self-weight)",
        },
    ],
    RoofFraming.CONVENTIONAL_RAFTERS_WITH_CEILING: [
        {"material": DeadLoadMaterial.PLYWOOD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "roof_sheathing_5_8in"},
        {"material": DeadLoadMaterial.GYPSUM_BOARD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "ceiling_gypsum_5_8in"},
        {"material": DeadLoadMaterial.MECHANICAL_DUCT_ALLOWANCE, "label": "mep_duct_allowance"},
        {
            "label": "conventional_rafters_ceiling_joists_misc",
            "psf": 4.25,
            "code_ref": "IRC 2024 Sec. R301.4 (framing & insulation self-weight)",
        },
    ],
    RoofFraming.EXPOSED_RAFTERS_VAULTED: [
        {"material": DeadLoadMaterial.PLYWOOD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "roof_sheathing_5_8in"},
        {"material": DeadLoadMaterial.GYPSUM_BOARD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "vaulted_finish_5_8in"},
        {
            "label": "vaulted_rafters_insulation_misc",
            "psf": 5.25,
            "code_ref": "IRC 2024 Sec. R301.4 (framing & insulation self-weight)",
        },
    ],
}

_EXTERIOR_WALL_LAYERS: Dict[ExteriorWallAssembly, List[Dict[str, Any]]] = {
    ExteriorWallAssembly.WOOD_FRAME_SIDING_OR_EFS: [
        {"material": DeadLoadMaterial.EXTERIOR_STUD_WALL_WOOD_SIDING, "label": "exterior_stud_wall_siding"},
        {
            "label": "sheathing_fasteners_misc",
            "psf": 1.0,
            "code_ref": "IRC 2024 Sec. R301.4 (actual/misc allowance)",
        },
    ],
    ExteriorWallAssembly.WOOD_FRAME_STUCCO: [
        {"material": DeadLoadMaterial.WOOD_STUDS_2X4_UNPLASTERED, "label": "wood_stud_framing"},
        {"material": DeadLoadMaterial.PLYWOOD_PER_EIGHTH_IN, "thickness_in": 0.5, "label": "wall_sheathing_1_2in"},
        {"material": DeadLoadMaterial.GYPSUM_BOARD_PER_EIGHTH_IN, "thickness_in": 0.5, "label": "interior_gypsum_1_2in"},
        {"material": DeadLoadMaterial.EXTERIOR_STUCCO_7_8_IN, "label": "exterior_stucco_7_8in"},
        {
            "label": "insulation_misc",
            "psf": 0.2,
            "code_ref": "IRC 2024 Sec. R301.4 (actual/misc allowance)",
        },
    ],
    ExteriorWallAssembly.CMU_MASONRY: [
        {"material": DeadLoadMaterial.CMU_8_IN_105_PCF_GROUT_32OC, "label": "cmu_8in_grout_32oc"},
        {
            "label": "wall_finish_allowance",
            "psf": 3.0,
            "code_ref": "IRC 2024 Sec. R301.4 (interior/exterior finish)",
        },
    ],
}

_FLOOR_FRAMING_LAYERS: Dict[FloorFraming, List[Dict[str, Any]]] = {
    FloorFraming.WOOD_JOIST_OR_TRUSS: [
        {"material": DeadLoadMaterial.WOOD_JOIST_FLOOR_2X12_16OC, "label": "wood_joist_floor_framing"},
        {"material": DeadLoadMaterial.HARDWOOD_FLOORING_7_8_IN, "label": "floor_finish_hardwood"},
        {"material": DeadLoadMaterial.GYPSUM_BOARD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "ceiling_gypsum_5_8in"},
        {
            "label": "mep_misc_allowance",
            "psf": 1.25,
            "code_ref": "IRC 2024 Sec. R301.4 (MEP/misc allowance)",
        },
    ],
    FloorFraming.WOOD_WITH_LIGHTWEIGHT_CONCRETE: [
        {"material": DeadLoadMaterial.WOOD_JOIST_FLOOR_2X12_16OC, "label": "wood_joist_floor_framing"},
        {
            "material": DeadLoadMaterial.LIGHTWEIGHT_CONCRETE_FILL_PER_IN,
            "thickness_in": 1.5,
            "label": "lightweight_concrete_topping_1_5in",
        },
        {"material": DeadLoadMaterial.HARDWOOD_FLOORING_7_8_IN, "label": "floor_finish_hardwood"},
        {"material": DeadLoadMaterial.GYPSUM_BOARD_PER_EIGHTH_IN, "thickness_in": 0.625, "label": "ceiling_gypsum_5_8in"},
        {"material": DeadLoadMaterial.MECHANICAL_DUCT_ALLOWANCE, "label": "mep_duct_allowance"},
        {
            "label": "misc_allowance",
            "psf": 0.25,
            "code_ref": "IRC 2024 Sec. R301.4 (misc allowance)",
        },
    ],
    FloorFraming.CONCRETE_SLAB: [
        {
            "material": DeadLoadMaterial.NORMAL_WEIGHT_CONCRETE_PER_IN,
            "thickness_in": 6.0,
            "label": "normal_weight_concrete_slab_6in",
        },
    ],
}


def estimate_roof_dead_load(
    roof_covering: RoofCovering | str = DEFAULT_ROOF_COVERING,
    roof_framing: RoofFraming | str = DEFAULT_ROOF_FRAMING,
    has_solar_pv: bool = False,
) -> Dict[str, Any]:
    """Compose a residential roof assembly dead load (psf) using aeclib Table C3.1-1a materials."""
    cov = RoofCovering(roof_covering)
    frm = RoofFraming(roof_framing)
    items: List[Dict[str, Any]] = list(_ROOF_COVERING_LAYERS[cov]) + list(_ROOF_FRAMING_LAYERS[frm])
    if has_solar_pv:
        items.append(
            {
                "label": "solar_pv_allowance",
                "psf": SOLAR_PV_ALLOWANCE_PSF,
                "code_ref": "IRC 2024 Sec. R301.4 (solar PV array & racking)",
            }
        )
    summary = sum_dead_loads(items)
    covering_psf = sum_dead_loads(_ROOF_COVERING_LAYERS[cov])["total_psf"]
    framing_psf = sum_dead_loads(_ROOF_FRAMING_LAYERS[frm])["total_psf"]
    return {
        "psf": summary["total_psf"],
        "roof_covering": cov.value,
        "roof_covering_psf": covering_psf,
        "roof_framing": frm.value,
        "roof_framing_psf": framing_psf,
        "solar_pv_psf": SOLAR_PV_ALLOWANCE_PSF if has_solar_pv else 0.0,
        "components": summary["components"],
        "code_refs": summary["code_refs"],
    }


def estimate_wall_dead_load(
    exterior_wall_assembly: ExteriorWallAssembly | str = DEFAULT_EXTERIOR_WALL_ASSEMBLY,
) -> Dict[str, Any]:
    """Compose a residential exterior wall dead load (psf) using aeclib Table C3.1-1a materials."""
    wall = ExteriorWallAssembly(exterior_wall_assembly)
    summary = sum_dead_loads(_EXTERIOR_WALL_LAYERS[wall])
    return {
        "psf": summary["total_psf"],
        "exterior_wall_assembly": wall.value,
        "components": summary["components"],
        "code_refs": summary["code_refs"],
    }


def estimate_floor_dead_load(
    floor_framing: FloorFraming | str = DEFAULT_FLOOR_FRAMING,
) -> Dict[str, Any]:
    """Compose an elevated framed floor dead load (psf) using aeclib Table C3.1-1a materials."""
    floor = FloorFraming(floor_framing)
    summary = sum_dead_loads(_FLOOR_FRAMING_LAYERS[floor])
    return {
        "psf": summary["total_psf"],
        "floor_framing": floor.value,
        "components": summary["components"],
        "code_refs": summary["code_refs"],
    }
