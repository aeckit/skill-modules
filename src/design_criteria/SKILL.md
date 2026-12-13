---
name: design-criteria
description: Guided ASCE 7-22 / IBC 2024 unified structural design criteria workflow for residential buildings. Collects and validates Gravity (Dead & Live), Wind (via aeclib with automatic Oahu K_zt & Exposure lookup), and Seismic (via the USGS ASCE 7-22 Building Codes API + aeclib) design parameters in project.json via aeckit-cli.
---

# Structural Design Criteria (`design-criteria`)

Use this skill when establishing or updating a building's **ASCE 7-22 / IBC 2024 Structural Design Criteria** (Gravity Dead/Live loads, Wind criteria, and Seismic criteria) for a residential project using `aeckit-cli` — for example, as the first design phase after receiving architectural drawings.

## Core Rules

1. **Let `aeckit-cli` own state, `aeclib` own building-code logic, and USGS own seismic ground motions.** Never compute wind/seismic factors or live-load minimums by hand or edit `reports/design_criteria.json` directly — always drive the module through `aeckit module design-criteria`.
2. **Extract what you can from architectural drawings, and confirm assumptions with the engineer.** When architectural PDFs are provided, inspect the Title Sheet, Floor Plan, Roof Plan, Building Sections, and Details to pre-identify:
   - `location` (street address or `"lat, lon"`),
   - `risk_category` (`II` for single- and two-family dwellings),
   - `has_elevated_floors` (`false` for 1-story slab-on-grade; `true` for 2+ story or raised framed floors),
   - `has_garage` (`true` if an attached/detached garage is shown),
   - `attic_type` (e.g., `uninhabitable_no_storage` for standard roof trusses, `none` for vaulted ceilings),
   - `roof_dead_load_psf` & `exterior_wall_dead_load_psf` (based on roofing, sheathing, framing, cladding, and ceiling assemblies shown in roof/wall details),
   - `enclosure_classification` (check opening-protection / windborne-debris notes — e.g., Honolulu R301.2.1.2 opening protection shutters/impact glazing -> `enclosed`; unprotected openings -> `partially_enclosed`).
3. **Never silently guess blocking site inputs.** Always confirm `location` (and `risk_category`), and — when outside Oahu's Risk Category II lookup grid, for Risk Categories I/III/IV, or when offline — obtain `basic_wind_speed_mph`, `exposure_category`, `k_zt`, `s_s`, and `s_1` explicitly from the engineer, project documents, or ASCE Hazard Tool / local AHJ.
4. **Automatic regional & API lookups happen automatically on `set`.**
   - **Oahu / Honolulu County Wind Grid (`aeclib`)**: Providing `location` automatically geocodes the site and resolves `k_zt`, `isolated_hill_or_escarpment`, `exposure_category`, and `verification_map_url` via `aeclib`. When `risk_category` is `II`, `basic_wind_speed_mph` also auto-resolves via `aeclib.us.structural.wind.get_basic_wind_speed` (for Risk Categories `I`, `III`, or `IV`, or sites outside Oahu, `basic_wind_speed_mph` unlocks for manual entry).
   - **USGS ASCE 7-22 Seismic API**: Once `location`, `risk_category`, and `site_class` are set, the module automatically queries `earthquake.usgs.gov/ws/building-codes/asce7-22/calculate` for $S_s$, $S_1$, $S_{MS}$, $S_{M1}$, $S_{DS}$, $S_{D1}$, $T_L$, and $PGA_M$, then derives $I_e$, SDC, and LFRS parameters ($R, C_t, x$) via `aeclib`. If offline or unavailable, it automatically unlocks manual `s_s`, `s_1`, and `t_l_sec` prompts.
5. **Batch confirmable defaults cleanly & tag provenance accurately.** Present `blocking_questions` and `confirmable_defaults` in plain engineering terms (grouped by Wind, Seismic, and Gravity) so the engineer can confirm or override in one turn. Pass `--source doc_extracted` for drawing-extracted values, `--source user_input` for engineer-provided values, and `--source user_confirmed` when confirming defaults.

## Step-by-Step Procedure

1. **Initialize or resume the module:**
   ```bash
   aeckit module design-criteria init --json
   ```
   *(If operating without a project context, append `--state <file.json>`.)*

2. **Review architectural drawings (if provided) and confirm inputs with the engineer:**
   - Ask for `blocking_questions` (`location`, plus any unlocked fallback questions such as `basic_wind_speed_mph` outside Oahu or for non-Risk-II structures).
   - Present a concise engineering summary of proposed values for `confirmable_defaults` (Risk Category, Enclosure, Site Class, LFRS, Roof/Wall Dead Loads, Attic Type, Slab-on-Grade vs. Elevated Floors, Garage) so the engineer can approve or adjust in one turn.

3. **Apply confirmed inputs in one round-trip:**
   ```bash
   aeckit module design-criteria set \
     --patch '{
       "location": "5066 Kilauea Avenue, Honolulu, HI 96816",
       "risk_category": "II",
       "use_conservative_ke": true,
       "enclosure_classification": "enclosed",
       "site_class": "DEFAULT",
       "lfrs_type": "wood_shear",
       "roof_dead_load_psf": 15.0,
       "roof_live_use": "roofs_ordinary_flat_pitched_curved",
       "exterior_wall_dead_load_psf": 12.0,
       "attic_type": "uninhabitable_no_storage",
       "has_elevated_floors": false,
       "has_garage": true
     }' \
     --source user_confirmed \
     --json
   ```
   - On Oahu for Risk Category II with internet access, Wind (`basic_wind_speed_mph`, `k_zt`, `exposure_category`) and Seismic (`s_s`, `s_1`, `s_ds`, `s_d1`, `t_l_sec`, `pga_m`) auto-resolve (`lookup_cached`) and the module reaches `COMPLETE` immediately.
   - Outside Oahu, for Risk Categories I/III/IV, or when offline, `status` remains `NEEDS_INPUT` with only the unresolved manual prompts (`basic_wind_speed_mph`, `exposure_category`, `isolated_hill_or_escarpment`, `s_s`, `s_1`, etc.) — ask the engineer and call `set` again.

4. **Present the verified Design Criteria summary & trace:**
   Once `status == "COMPLETE"`, run:
   ```bash
   aeckit module design-criteria trace --json
   ```
   Present a clean **Sheet S001-style Structural Design Criteria** summary covering Gravity, Wind, and Seismic criteria, include `verification_map_url` (for Oahu wind exhibit export) and `usgs_request_url` (for USGS seismic verification), highlight any advisories (e.g., SDC D detailing or sheltered $K_{zt}$ notes), and confirm the SSoT path updated in `project.json`.
