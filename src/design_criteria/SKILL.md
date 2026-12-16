---
name: design-criteria
description: Branching ASCE 7-22 / IBC 2024 unified structural design criteria workflow for buildings. Guides occupancy-to-Risk-Category, geotechnical Site Class (incl. Site Class F), USGS seismic + SDC-driven LFRS, Oahu wind map method (V_eff vs. nominal V + K_zt), windborne debris opening protection -> enclosure (GC_pi), and assembly-driven gravity dead/live loads via aeckit-cli and aeclib.
---

# Structural Design Criteria (`design-criteria`)

Use this skill when establishing or updating a building's **ASCE 7-22 / IBC 2024 Structural Design Criteria** (Gravity, Wind, and Seismic) via `aeckit-cli`.

## Built-In Engineering Branches

The module adapts its questions based on upstream facts rather than asking a flat questionnaire:

1. **Building Type → Risk Category & Live Loads**: Choosing `building_type` (e.g., `single_family_dwelling`, `multifamily`, `assembly`, `essential_facility`) automatically derives `risk_category` (`I`–`IV`) and default gravity live-load categories (all overridable).
2. **Geotechnical Screening → Site Class (incl. Site Class F)**:
   - `has_geotech_report = false` → automatically sets `site_class = "DEFAULT"` (ASCE 7-22 Sec. 11.4.3).
   - `has_geotech_report = true` → unlocks NEHRP `site_class` (`A`–`F`). Selecting `F` bypasses USGS and unlocks site-specific `s_ds`, `s_d1`, and `t_l_sec`.
3. **USGS Seismic + SDC → LFRS Selection**:
   - Queries `earthquake.usgs.gov/ws/building-codes/asce7-22/calculate` automatically (or falls back to manual `s_s`/`s_1` if offline), then classifies **SDC** via `aeclib`.
   - **SDC `A`** → skips LFRS selection (ASCE 7-22 Sec. 1.4 integrity forces only).
   - **SDC `B`–`F`** → unlocks `lfrs_type` (and emits SDC D+ detailing advisories for `D`–`F`).
4. **Oahu Risk Category II Wind Map Methodology**:
   - On Oahu for Risk Category `II`, unlocks `oahu_wind_method`:
     - `effective_wind_speed` *(default)* → samples Honolulu's Risk II $V_{eff}$ map (`aeclib.us.structural.wind.get_basic_wind_speed`) and sets **$K_{zt} = 1.0$** so topography is not double-counted.
     - `nominal_v_with_kzt` → samples `aeclib`'s $K_{zt}$ contour map (`get_kzt`) and prompts for nominal $V$.
   - For Risk Categories `I`, `III`, `IV` or outside Oahu, skips `oahu_wind_method` and prompts for `basic_wind_speed_mph`.
5. **Windborne Debris Opening Protection → Enclosure Classification ($GC_{pi}$)**:
   - On Oahu or where $V \ge 130\text{ mph}$, asks `openings_protected_windborne_debris`:
     - `true` → `enclosed` ($GC_{pi} = \pm 0.18$).
     - `false` → `partially_enclosed` ($GC_{pi} = \pm 0.55$) + Hawaii Residential Safe Room advisory (ROH R301.2.1.2 Exception 2).
   - In non-WDR regions ($V < 130\text{ mph}$), skips opening protection and asks `enclosure_classification` directly.
6. **Gravity Assemblies → Dead Loads & Attic / Elevated Floor Branches**:
   - Derives `roof_dead_load_psf` from `roof_covering` + `roof_framing` + `has_solar_pv` (`+3.0 psf`), and `exterior_wall_dead_load_psf` from `exterior_wall_construction` (all directly overridable).
   - Skips `attic_type` automatically when `roof_framing = "exposed_rafters_vaulted"`.
   - Unlocks `floor_framing_type` (deriving `floor_dead_load_psf`) and `floor_live_use` only when `has_elevated_floors = true`.

## Core Rules

1. **Let `aeckit-cli` own state, `aeclib` own building-code logic, and USGS own seismic ground motions.** Always drive the module through `aeckit module design-criteria`; never compute code factors manually or edit `reports/design_criteria.json`.
2. **Extract architectural assembly and project facts from drawings first**, then present `blocking_questions` and `confirmable_defaults` in plain engineering language (grouped cleanly) so the engineer can confirm or override in minimal turns.
3. **Never silently guess blocking site inputs** (`location`, or unlocked manual `site_class`, `basic_wind_speed_mph`, `exposure_category`, `s_s`/`s_1`, or Site Class F `s_ds`/`s_d1`).
4. **Tag provenance accurately**: `--source doc_extracted` for drawing-extracted facts, `--source user_input` for engineer-provided inputs, and `--source user_confirmed` when confirming defaults.

## Step-by-Step Procedure

1. **Initialize or resume the module:**
   ```bash
   aeckit module design-criteria init --json
   ```
   *(Without a company/project config, append `--state <file.json or dir>` — outputs stay clean in the target JSON while provenance writes to a sibling `reports/` directory.)*

2. **Collect and submit Turn 1 (location + building/geotech/assembly profile):**
   ```bash
   aeckit module design-criteria set \
     --patch '{
       "location": "5066 Kilauea Avenue, Honolulu, HI 96816",
       "building_type": "single_family_dwelling",
       "has_geotech_report": false,
       "use_conservative_ke": true,
       "roof_covering": "standing_seam_metal",
       "roof_framing": "prefab_trusses_with_ceiling",
       "has_solar_pv": true,
       "exterior_wall_construction": "wood_frame_siding_or_efs",
       "has_elevated_floors": false,
       "has_garage": true
     }' \
     --source user_confirmed \
     --json
   ```
   Inspect the returned `NEEDS_INPUT` payload to see which engineering branches unlocked (e.g., on Oahu + SDC D: `lfrs_type`, `oahu_wind_method`, `attic_type`, followed by `openings_protected_windborne_debris`).

3. **Confirm the unlocked branch decisions** (or batch them into Turn 1 if already confirmed with the engineer):
   ```bash
   aeckit module design-criteria set \
     --patch '{
       "lfrs_type": "wood_shear",
       "oahu_wind_method": "effective_wind_speed",
       "openings_protected_windborne_debris": true,
       "attic_type": "uninhabitable_no_storage"
     }' \
     --source user_confirmed \
     --json
   ```

4. **Summarize the verified Design Criteria & trace:**
   Once `status == "COMPLETE"`, run:
   ```bash
   aeckit module design-criteria trace --json
   ```
   Present a concise Sheet `S001`-style summary covering Gravity (with assembly breakdown), Wind (with `verification_map_url` and any WDR/effective-V advisories), and Seismic (with `usgs_request_url` and SDC advisories), and confirm the SSoT path updated.
