---
name: wind-criteria
description: Guided ASCE 7-22 Chapter 26 workflow for collecting, validating, and recording site wind design criteria in project.json via aeckit-cli and aeclib.
---

# Wind Load Criteria (`wind-criteria`)

Use this skill when the user wants to establish or update **ASCE 7-22 Chapter 26 Wind Load Criteria** (`V`, Risk Category, Exposure Category, $K_d$, $K_e$, $K_{zt}$, and $GC_{pi}$) for a project using `aeckit-cli`.

## Core Rules

1. **Let `aeckit-cli` own state and `aeclib` own calculations.** Never compute wind factors manually or edit `reports/wind_criteria.json` directly — always drive the module through `aeckit module wind-criteria`.
2. **Never silently guess blocking site inputs.** Always obtain `location`, `basic_wind_speed_mph` (from the user, project documents, or ASCE Hazard Tool / local AHJ), and `exposure_category` explicitly.
3. **Batch confirmable defaults cleanly.** Present all `blocking_questions` and `confirmable_defaults` from the CLI output in plain English so the human can answer and confirm defaults in a single turn.
4. **Tag provenance accurately.** Pass `--source user_input` for user-provided facts, `--source user_confirmed` when the user confirms defaults, and `--source doc_extracted` when extracting values from drawings or reports.

## Step-by-Step Procedure

1. **Initialize or resume the module:**
   ```bash
   aeckit module wind-criteria init --json
   ```
   *(If operating without a project context, append `--state <file.json>`.)*

2. **Translate `NEEDS_INPUT` to the human:**
   - Clearly ask every item in `blocking_questions` (`location`, `basic_wind_speed_mph`, `exposure_category`, plus any dynamically unlocked fields like `k_zt` or `site_elevation_ft`).
   - List `confirmable_defaults` concisely and ask whether to accept them as a batch or override any item.

3. **Apply answers and advance in one round-trip:**
   ```bash
   aeckit module wind-criteria set \
     --patch '{"location": "Renton, WA", "basic_wind_speed_mph": 98, "exposure_category": "B", "risk_category": "II", "isolated_hill_or_escarpment": false, "use_conservative_ke": true, "enclosure_classification": "enclosed"}' \
     --source user_confirmed \
     --json
   ```
   - If the response is still `NEEDS_INPUT` (for example, `isolated_hill_or_escarpment: true` unlocked `k_zt`, or `use_conservative_ke: false` unlocked `site_elevation_ft`), ask the newly unlocked questions and call `set` again.

4. **Summarize the verified result & trace:**
   Once `status == "COMPLETE"`, run:
   ```bash
   aeckit module wind-criteria trace --json
   ```
   Present a concise human-readable summary of the final wind criteria and confirm the SSoT path updated in `project.json`.
