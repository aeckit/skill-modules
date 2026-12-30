---
name: building-model
description: Extract minimal 3D structural building geometry (grids, levels, plates, walls, beams, columns) from a floor plan screenshot or PDF into aeclib.building/v0 JSON, validate with aeclib-schema, and render headless Plan, Elevation, and 3D Isometric SVGs with @aeclib/viz-engine (no local server needed).
---

# Building Geometry Model (`building-model`)

Use this skill when the user provides a **floor plan screenshot** (or rendered PDF page) and wants to extract minimal structural geometry into **`aeclib.building/v0`** (`aeclib/schema`) and visualize it with **`@aeclib/viz-engine`**.

## Core Rules

1. **No local server needed.** `@aeclib/viz-engine` runs headlessly via Node CLI (`dist/cli.js`), writing crisp `.svg` files directly to disk in milliseconds.
2. **One vision pass, staged human verification.** Inspect the screenshot **once** to draft minimal geometry (`grids`, `levels`, `plates`, `walls`, `beams`, `columns`), then confirm any missing vertical/framing inputs with the engineer in plain terms before finalizing.
3. **Keep extraction minimal and structural.** Ignore furniture, appliances, door swings, and millwork. Focus only on:
   - **Gridlines** (`grids.x`, `grids.y` in decimal feet, origin `(0, 0)` at bottom-left, `+X` East, `+Y` North)
   - **Levels & Plates** (`levels` bottom-to-top in ft; closed CCW `plates` polygons with `span_dir` and `roof` surface)
   - **Walls** (exterior perimeter + major interior walls, tagged with `structural_role`: `bearing`, `shear`, `both`, or `partition`)
   - **Beams & Columns** (transfer girders, collectors/drag struts, posts supporting open spans)
4. **Never silently invent missing story heights or framing intent.** If only a plan screenshot is provided (no elevation/section), explicitly ask the engineer for story/plate height(s), roof type/pitch, and primary framing direction (`span_dir`)—or clearly flag assumed defaults for confirmation.
5. **Always visually inspect rendered SVGs.** After `status == "COMPLETE"`, inspect the generated `plan.svg`, `elev_*.svg`, and `iso_*.svg` (or present their paths) to verify zero missed walls, inverted grids, or mis-aligned beams/columns.

## Step-by-Step Procedure

1. **Initialize the module:**
   ```bash
   aeckit module building-model init --json
   ```
   *(Outside a project directory, pass `--state <state.json>`.)*

2. **Extract draft geometry from the screenshot in one visual pass:**
   - Read grid bubbles and dimension chains first (`grids.x` left-to-right, `grids.y` bottom-to-top).
   - Snap floor/roof plate polygons to those exact grid coordinates (CCW winding).
   - Extract continuous wall lines, noticing any open spans (e.g., an interior gridline interrupted by a kitchen/living space that requires either clear-span trusses or a girder + posts).
   - Check what is **missing** from a plan-only screenshot (story height, roof type/pitch, bearing vs. partition roles, beam/column intent).

3. **Confirm missing assumptions and submit via `set`:**
   ```bash
   aeckit module building-model set \
     --patch '{
       "title": "2 Bedroom Unit (907 SF)",
       "source_kind": "screenshot",
       "source_image_path": "/path/to/plan.jpg",
       "grids_json": "{\"x\":[{\"id\":\"3\",\"pos\":0},{\"id\":\"2\",\"pos\":11},{\"id\":\"1\",\"pos\":22}],\"y\":[{\"id\":\"C\",\"pos\":0},{\"id\":\"B\",\"pos\":10},{\"id\":\"A\",\"pos\":40}]}",
       "levels_json": "[{\"id\":\"L1\",\"label\":\"Level 1\",\"elevation\":0},{\"id\":\"ROOF\",\"label\":\"Roof\",\"elevation\":9}]",
       "plates_json": "[...]",
       "walls_json": "[...]",
       "beams_json": "[...]",
       "columns_json": "[...]",
       "output_dir": ".runs/building-model",
       "render_views": "plan,elev,iso",
       "render_theme": "light",
       "iso_corner": "SW",
       "elevation_dir": "south"
     }' \
     --source doc_extracted \
     --json
   ```

4. **Verify output and trace:**
   ```bash
   aeckit module building-model trace --json
   ```
   Report the validated `building_model.json` path, summary counts/areas, and the rendered SVG file paths (`plan.svg`, `elev_south.svg`, `iso_sw.svg`).
