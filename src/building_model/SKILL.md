---
name: building-model
description: Extract minimal 3D structural building geometry (grids, levels, plates, walls, beams, columns) from a floor plan screenshot or PDF into standalone building_model.json (aeclib.building/v0), validate with aeclib-schema + engineering sanity checks, verify interactively via aecviz (#z= deep-link) and optional headless SVGs, and record a verified summary in project.json.
---

# Building Geometry Model (`building-model`)

Use this skill when the user provides a **floor plan screenshot**, **rendered PDF page**, or **CAD/JSON geometry** and wants to extract, validate, and visually verify minimal structural geometry in **`aeclib.building/v0`** (`aeclib/schema`) using **`@aeclib/aecviz`**.

## Architecture & Division of Labor

- **Agent (perception & semantic reading):** Inspects plans/elevations once in dependency order (**dimension chains → levels → grids → plates → walls/beams/columns**), tags structural roles (`bearing`/`shear`/`both`/`partition`), and records any inferred/assumed items clearly.
- **Deterministic Module (`aeckit-cli` + `aeclib-schema`):** Enforces strict `aeclib.building/v0` schema & topology rules, runs engineering sanity checks (area reconciliation vs. `reference_area_sf`, roof pitch vs. wall `top_elevation` math, grid snap drift), computes canonical `model_sha256`, builds a client-side `aecviz` verification URL (`https://aeclib.github.io/aecviz/#z=...`), and optionally renders headless SVGs (`plan.svg`, `elev_*.svg`, `iso_*.svg`) when local `@aeclib/aecviz` CLI is installed.
- **Engineer (`aecviz` interactive review):** Opens `verification_viz_url` in the browser (100% client-side, never uploaded to any server), inspects 3D Iso / Plan / Elevation, edits directly if needed (`{ } → Download JSON` over `building_model.json`), and confirms `geometry_verified = true`.

## Core Rules

1. **Canonical file location:** Store the pure `aeclib.building/v0` JSON in **`building_model.json` next to `project.json`** (never name it `building.json` next to `project.json`, because `aeckit-cli` treats `building.json` as a legacy project SSoT alias). The module keeps `project.json["building_model"]` concise with the pointer, `model_sha256`, verification URL, and geometric summary.
2. **Keep geometry pure (decoupled from loads):** Populate spatial geometry and structural intent tags (`kind`, `roof`, `span_dir`, `load_group`, `role`, `structural_role`, `openings`), and **leave `dead_psf` / `live_psf` unset** so `design-criteria` remains the single source of truth for unit loads.
3. **Never do mental `ft-in` arithmetic:** Convert architectural dimension strings (e.g., `12'-9"`, `37'-4"`) deterministically using `building_model.parse_architectural_length(...)` or Python math into decimal feet (`units: "ft"`).
4. **Follow `aeclib.building/v0` conventions strictly:**
   - **Right-handed axes:** `+X` = East (`grids.x`), `+Y` = North (`grids.y`), `+Z` = Up (`elevation = 0.0` at base level).
   - **Polygons:** Counter-clockwise (CCW) closed vertex lists `[[x, y], ...]` without repeating the first vertex.
   - **Snap to grids:** Align walls, beams, columns, and plate corners cleanly to declared `grids.x` / `grids.y` coordinates and set `grid_ref` where applicable.
5. **Never silently invent missing vertical or framing intent:** If only a plan screenshot is provided (no elevation/section), explicitly ask the engineer for story/plate height(s), roof type/pitch, and primary framing direction (`span_dir`)—or flag assumed defaults clearly in `notes`.
6. **Never auto-confirm `geometry_verified = true`:** Always present the summary, advisories, and `verification_viz_url` (plus any rendered SVG paths) to the engineer and wait for explicit confirmation (`--source user_confirmed`).

## Two Input Modes

- **`input_mode: "file"` (recommended for larger models & `aecviz` edit round-trips):** Write `<project_dir>/building_model.json` directly and pass `model_path`.
- **`input_mode: "inline"` (default, great for quick staged extraction):** Pass `grids_json`, `levels_json`, `plates_json`, `walls_json`, `beams_json`, `columns_json`, and `output_dir` (the module writes `<output_dir>/building_model.json`).

## Step-by-Step Procedure

1. **Initialize the module:**
   ```bash
   aeckit module building-model init --json
   ```
   *(Outside a configured company/project directory, pass `--state <project_dir>`.)*

2. **Extract geometry and submit for deterministic validation & `aecviz` link generation:**

   **File-backed flow (recommended next to `project.json`):**
   ```bash
   aeckit module building-model set \
     --patch '{
       "title": "2 Bedroom Unit (907 SF)",
       "input_mode": "file",
       "source_kind": "screenshot",
       "source_image_path": "2br-907sf-plan.jpg",
       "has_reference_area": true,
       "reference_area_sf": 907.0,
       "model_path": "companies/demo/unit-2br/building_model.json",
       "output_dir": "companies/demo/unit-2br/reports/building_model_views",
       "render_views": "plan,elev,iso",
       "render_theme": "light",
       "iso_corner": "SW",
       "elevation_dir": "south"
     }' \
     --source doc_extracted \
     --json
   ```

   **Or inline JSON flow:**
   ```bash
   aeckit module building-model set \
     --patch '{
       "title": "2 Bedroom Unit (907 SF)",
       "input_mode": "inline",
       "source_kind": "screenshot",
       "source_image_path": "2br-907sf-plan.jpg",
       "has_reference_area": false,
       "grids_json": "{\"x\":[{\"id\":\"3\",\"pos\":0},{\"id\":\"2\",\"pos\":11},{\"id\":\"1\",\"pos\":22}],\"y\":[{\"id\":\"C\",\"pos\":0},{\"id\":\"B\",\"pos\":10},{\"id\":\"A\",\"pos\":40}]}",
       "levels_json": "[{\"id\":\"L1\",\"label\":\"Level 1\",\"elevation\":0},{\"id\":\"ROOF\",\"label\":\"Roof\",\"elevation\":9}]",
       "plates_json": "[...]",
       "walls_json": "[...]",
       "beams_json": "[]",
       "columns_json": "[]",
       "output_dir": ".runs/building-model",
       "render_views": "plan,elev,iso",
       "render_theme": "light",
       "iso_corner": "SW",
       "elevation_dir": "south"
     }' \
     --source doc_extracted \
     --json
   ```

3. **Present verification link, summary, and advisories to the engineer:**
   Inspect `resolved.verification_viz_url` and `aeckit module building-model trace --json`, and share:
   - The clickable **`verification_viz_url`** (`https://aeclib.github.io/aecviz/#z=...` — runs entirely in the browser, no local server required).
   - Summary table: levels, grid dimensions, bounding box, plate areas (vs. `reference_area_sf` if provided), wall counts/lengths, any rendered SVG paths, and any advisories (`area_reconciliation_delta`, `roof_pitch_elevation_mismatch`, `grid_snap_drift`).
   - Remind the engineer: *"If anything needs adjustment, edit directly in `aecviz`, click `{ } → Download JSON` to overwrite `building_model.json`, and let me know."*

4. **Handle edits (if `building_model.json` was updated):**
   Re-submit `model_path` (in file mode) or updated inline fields so the module re-validates, recomputes `model_sha256`, refreshes `verification_viz_url`, and re-renders SVGs:
   ```bash
   aeckit module building-model set \
     --patch '{"model_path": "companies/demo/unit-2br/building_model.json"}' \
     --source user_confirmed \
     --json
   ```
   *(If `building_model.json` changes on disk without re-validating, the stale-hash guard blocks `geometry_verified=true` until re-validated.)*

5. **Finalize after engineer sign-off:**
   ```bash
   aeckit module building-model set \
     --patch '{"geometry_verified": true}' \
     --source user_confirmed \
     --json
   ```
   Run `aeckit module building-model trace --json` and confirm `status == "COMPLETE"` with `project.json["building_model"]` updated cleanly.
