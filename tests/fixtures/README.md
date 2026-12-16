# Synthetic Test Fixtures

Read-only, non-confidential project states structured in `aeckit-cli`'s native `companies/<company>/<project>/` layout (`project.json` SSoT + `reports/<module>.json` provenance & trace).

## Available Scenarios (`company = synthetic`)

| Project ID | Status | What It Exercises |
|---|---|---|
| `oahu-1story-sog` | `COMPLETE` | Oahu Risk Cat II, 1-story SOG, 2-car garage, solar PV (`18 psf` roof); `effective_wind_speed` ($V = 141.0\text{ mph}$, $K_{zt} = 1.0$, Exposure `B`), protected openings (`enclosed`), USGS SDC `D`. |
| `oahu-1story-sog-fresh` | `NEEDS_INPUT` | Fresh `project.json` metadata only (no `reports/`). Ideal for testing `init`, `wizard`, or a full agent walkthrough from scratch. |
| `oahu-risk-iii-community` | `NEEDS_INPUT` | `assembly` building → Risk Cat III (skips Oahu Risk II $V_{eff}$ grid), vaulted roof (skips attic), paused on manual `basic_wind_speed_mph`. |
| `oahu-sheltered-valley` | `COMPLETE` | Oahu sheltered valley (`21.41, -157.82`) using `nominal_v_with_kzt` ($V = 130\text{ mph}$, $K_{zt} = 0.90 < 1.0$), geotech Site Class `C`, SDC `C`. |
| `mainland-2story-denver` | `COMPLETE` | Unmapped mainland (`Denver, CO`, 5,280 ft), non-WDR, 2-story elevated framed floors, non-conservative $K_e = 0.8260$, SDC `A` (skips LFRS), `aeclib` two-period seismic fallback. |

## Usage

**Inspect without modifying fixtures (direct `--state` path, no company/project flags needed):**
```bash
aeckit module design-criteria trace --state tests/fixtures/companies/synthetic/oahu-1story-sog
```

**Copy to a scratch workspace (`.runs/` is gitignored) before mutating or running `set` / `wizard`:**
```bash
rm -rf .runs/companies && mkdir -p .runs
cp -R tests/fixtures/companies .runs/companies

# Resume the Risk Category III scenario and supply manual V:
aeckit module design-criteria next --state .runs/companies/synthetic/oahu-risk-iii-community --json

aeckit module design-criteria set \
  --state .runs/companies/synthetic/oahu-risk-iii-community \
  --patch '{"basic_wind_speed_mph": 150}' \
  --source user_input --json

# Or walk through the fresh Oahu project interactively:
aeckit module design-criteria wizard --state .runs/companies/synthetic/oahu-1story-sog-fresh
```
