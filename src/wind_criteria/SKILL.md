---
name: wind-criteria
description: Guided ASCE 7-22 Chapter 26 workflow for collecting, validating, and recording site wind design criteria in project.json via aeckit-cli and aeclib (with automatic K_zt and Exposure lookup for supported regions such as Honolulu County / Oahu).
---

# Wind Load Criteria (`wind-criteria`)

Use this skill when the user wants to establish or update **ASCE 7-22 Chapter 26 Wind Load Criteria** (`V`, Risk Category, Exposure Category, $K_d$, $K_e$, $K_{zt}$, and $GC_{pi}$) for a project using `aeckit-cli`.

## Core Rules

1. **Let `aeckit-cli` own state and `aeclib` own calculations.** Never compute wind factors manually or edit `reports/wind_criteria.json` directly — always drive the module through `aeckit module wind-criteria`.
2. **Collect location first (or alongside basic wind speed).** When `location` is set (street address or `"lat, lon"`), the module geocodes it and calls `aeclib`'s deterministic coordinate lookup grids (`get_kzt` and `get_exposure_category`). For supported regions (such as Honolulu County / Oahu), $K_{zt}$ and Exposure Category resolve automatically and those manual prompts are skipped.
3. **Never silently guess blocking site inputs.** Always obtain `location`, `basic_wind_speed_mph` (from the user, project documents, or ASCE Hazard Tool / local AHJ), and — for regions outside `aeclib`'s lookup grids — `exposure_category` explicitly.
4. **Batch confirmable defaults cleanly.** Present `blocking_questions` and `confirmable_defaults` in plain engineering terms (avoiding raw JSON schema keys when talking to non-developers) so the user can answer and confirm defaults in a single turn.
5. **Tag provenance accurately.** Pass `--source user_input` for user-provided facts, `--source user_confirmed` when confirming defaults, and `--source doc_extracted` when extracting values from drawings or reports.

## Step-by-Step Procedure

1. **Initialize or resume the module:**
   ```bash
   aeckit module wind-criteria init --json
   ```
   *(If operating without a project context, append `--state <file.json>`.)*

2. **Translate `NEEDS_INPUT` to the human:**
   - Ask for every item in `blocking_questions` (`location`, `basic_wind_speed_mph`, plus any unlocked follow-ups such as `exposure_category`, `k_zt`, or `site_elevation_ft`).
   - List `confirmable_defaults` concisely and ask whether to accept them as a batch or override any item.

3. **Apply answers and advance in one round-trip:**
   ```bash
   aeckit module wind-criteria set \
     --patch '{"location": "1234 Nuuanu Ave, Honolulu, HI", "basic_wind_speed_mph": 105, "risk_category": "II", "use_conservative_ke": true, "enclosure_classification": "enclosed"}' \
     --source user_confirmed \
     --json
   ```
   - If the site is in a supported grid region (e.g., Oahu), `k_zt` and `exposure_category` auto-resolve (`lookup_cached`) and the module completes immediately.
   - If the site is outside supported grid regions, `status` remains `NEEDS_INPUT` with `exposure_category` and `isolated_hill_or_escarpment` unlocked — ask the user and call `set` again.

4. **Summarize the verified result & trace:**
   Once `status == "COMPLETE"`, run:
   ```bash
   aeckit module wind-criteria trace --json
   ```
   Present a concise human-readable summary of the final wind criteria, include `verification_map_url` (when present) so the engineer can inspect the pinned map and export the permit-submittal PDF exhibit, and confirm the SSoT path updated in `project.json`.
