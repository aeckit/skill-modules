"""Headless subprocess bridge to @aeclib/aecviz CLI (no local server required)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence


def discover_viz_cli(explicit_cli_path: Optional[str] = None) -> List[str]:
    """
    Locate the @aeclib/aecviz headless CLI command.

    Resolution order:
      1. explicit_cli_path argument
      2. AECLIB_VIZ_CLI environment variable
      3. Sibling workspace checkout `.../aeclib-org/aecviz/dist/cli.js` (or legacy `viz-engine`)
      4. `aeclib-viz` binary on PATH
    """
    candidates: List[Path] = []
    if explicit_cli_path:
        candidates.append(Path(explicit_cli_path).expanduser().resolve())
    env_cli = os.environ.get("AECLIB_VIZ_CLI")
    if env_cli:
        candidates.append(Path(env_cli).expanduser().resolve())

    # Sibling monorepo / org checkout fallback (e.g. aec-projects/aeclib-org/aecviz)
    here = Path(__file__).resolve()
    for parent in here.parents:
        for repo_name in ("aecviz", "viz-engine"):
            sibling = parent / "aeclib-org" / repo_name / "dist" / "cli.js"
            if sibling.is_file():
                candidates.append(sibling)
            direct_sibling = parent / repo_name / "dist" / "cli.js"
            if direct_sibling.is_file():
                candidates.append(direct_sibling)
        if candidates:
            break

    node_bin = shutil.which("node")
    for cand in candidates:
        if cand.is_file():
            if cand.suffix in {".js", ".cjs", ".mjs"}:
                if not node_bin:
                    raise RuntimeError("Node.js ('node') is required on PATH to run @aeclib/viz-engine.")
                return [node_bin, str(cand)]
            return [str(cand)]

    global_bin = shutil.which("aeclib-viz")
    if global_bin:
        return [global_bin]

    raise FileNotFoundError(
        "Could not locate @aeclib/aecviz CLI. Build aeclib-org/aecviz (`npm run build`), "
        "install `aeclib-viz` on PATH, or set AECLIB_VIZ_CLI=/path/to/aecviz/dist/cli.js."
    )


def render_building_views(
    model_json_path: Path,
    output_dir: Path,
    views: Sequence[str] = ("plan", "elev", "iso"),
    theme: str = "light",
    corner: str = "SW",
    elevation_dir: str = "south",
    cli_path: Optional[str] = None,
) -> Dict[str, str]:
    """
    Invoke @aeclib/viz-engine headlessly to render SVG views directly to disk.

    Returns a mapping of view name -> absolute SVG output path.
    """
    base_cmd = discover_viz_cli(cli_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered: Dict[str, str] = {}

    for raw_view in views:
        view = raw_view.strip().lower()
        if not view:
            continue
        if view in {"plan"}:
            out_file = output_dir / "plan.svg"
            cmd = [*base_cmd, "render", str(model_json_path), "--view", "plan", "--theme", theme, "--out", str(out_file)]
        elif view in {"elev", "elevation"}:
            view = "elev"
            out_file = output_dir / f"elev_{elevation_dir}.svg"
            cmd = [
                *base_cmd,
                "render",
                str(model_json_path),
                "--view",
                "elev",
                "--dir",
                elevation_dir,
                "--theme",
                theme,
                "--out",
                str(out_file),
            ]
        elif view in {"iso", "isometric"}:
            view = "iso"
            out_file = output_dir / f"iso_{corner.lower()}.svg"
            cmd = [
                *base_cmd,
                "render",
                str(model_json_path),
                "--view",
                "iso",
                "--corner",
                corner,
                "--theme",
                theme,
                "--out",
                str(out_file),
            ]
        else:
            raise ValueError(f"Unsupported view '{raw_view}'. Expected plan, elev, or iso.")

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=20.0)
        if proc.returncode != 0:
            err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
            raise RuntimeError(f"@aeclib/viz-engine failed rendering '{view}': {err}")
        rendered[view] = str(out_file.resolve())

    return rendered
