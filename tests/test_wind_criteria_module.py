from __future__ import annotations

import json
from pathlib import Path
from typing import List

import pytest

from aeckit.cli import main
from aeckit.runtime import ModuleEngine, StateStore, run_wizard
from wind_criteria import WindCriteriaModule

SRC_MODULES_DIR = Path(__file__).resolve().parents[1] / "src"


def test_wind_criteria_init_and_ssot_completion(tmp_path):
    proj_dir = tmp_path / "companies" / "demo" / "house-1"
    proj_dir.mkdir(parents=True)
    proj_file = proj_dir / "project.json"
    proj_file.write_text(json.dumps({"id": "house-1", "name": "House 1", "stories": 2}), encoding="utf-8")

    store = StateStore(company_id="demo", project_id="house-1", base_path=tmp_path / "companies")
    engine = ModuleEngine(WindCriteriaModule(), store)

    init_out = engine.init()
    assert init_out["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in init_out["blocking_questions"]] == [
        "location",
        "basic_wind_speed_mph",
        "exposure_category",
    ]
    assert [q["field"] for q in init_out["confirmable_defaults"]] == [
        "risk_category",
        "isolated_hill_or_escarpment",
        "use_conservative_ke",
        "enclosure_classification",
    ]

    done = engine.set(
        {
            "location": "Renton, WA",
            "basic_wind_speed_mph": 98.0,
            "exposure_category": "B",
            "risk_category": "II",
            "isolated_hill_or_escarpment": False,
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
        },
        source="user_confirmed",
    )
    assert done["status"] == "COMPLETE"
    assert done["outputs"]["basic_wind_speed_mph"] == 98.0
    assert done["outputs"]["k_d"] == 0.85
    assert done["outputs"]["k_e"] == 1.0
    assert done["outputs"]["k_zt"] == 1.0
    assert done["outputs"]["gc_pi_pos"] == 0.18
    assert done["outputs"]["gc_pi_neg"] == -0.18

    saved = json.loads(proj_file.read_text(encoding="utf-8"))
    assert saved["stories"] == 2
    assert saved["wind_criteria"]["exposure_category"] == "B"
    assert "_modules" not in saved

    report_file = proj_dir / "reports" / "wind_criteria.json"
    assert report_file.exists()
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["project_id"] == "house-1"
    assert report["status"] == "COMPLETE"
    assert report["fields"]["k_d"]["source"] == "derived"


def test_wind_criteria_topography_and_elevation_branches(tmp_path):
    store = StateStore(state_file=tmp_path / "wind.json")
    engine = ModuleEngine(WindCriteriaModule(), store)

    # Enable both optional branches: isolated hill AND non-conservative K_e
    mid = engine.set(
        {
            "location": "Denver, CO",
            "basic_wind_speed_mph": 115.0,
            "risk_category": "II",
            "exposure_category": "C",
            "isolated_hill_or_escarpment": True,
            "use_conservative_ke": False,
            "enclosure_classification": "partially_enclosed",
        }
    )
    assert mid["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in mid["blocking_questions"]] == ["k_zt", "site_elevation_ft"]

    # Reject invalid k_zt < 1.0
    with pytest.raises(ValueError):
        engine.set({"k_zt": 0.9, "site_elevation_ft": 5000.0})

    done = engine.set({"k_zt": 1.25, "site_elevation_ft": 5000.0})
    assert done["status"] == "COMPLETE"
    assert done["outputs"]["k_zt"] == 1.25
    assert done["outputs"]["k_e"] == pytest.approx(0.8344, abs=1e-4)
    assert done["outputs"]["gc_pi_pos"] == 0.55
    assert done["outputs"]["gc_pi_neg"] == -0.55

    # Flip back to conservative K_e and verify downstream recomputation
    updated = engine.set({"use_conservative_ke": True}, source="user_confirmed")
    assert updated["status"] == "COMPLETE"
    assert updated["outputs"]["k_e"] == 1.0


def test_wind_criteria_human_wizard(tmp_path):
    state_file = tmp_path / "wizard_project.json"
    store = StateStore(state_file=state_file)
    engine = ModuleEngine(WindCriteriaModule(), store)

    answers = iter(["Renton, WA", "98", "B", "Y"])
    transcript: List[str] = []

    final = run_wizard(engine, input_fn=lambda _: next(answers), output_fn=transcript.append)
    assert final["status"] == "COMPLETE"
    assert final["outputs"]["basic_wind_speed_mph"] == 98.0
    assert final["outputs"]["k_d"] == 0.85

    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["wind_criteria"]["location"] == "Renton, WA"
    assert saved["_modules"]["wind-criteria"]["fields"]["risk_category"]["source"] == "user_confirmed"


def test_wind_criteria_cli_end_to_end(tmp_path, capsys):
    state_file = tmp_path / "cli_wind.json"

    # 1. Discover module from src/
    main(["module", "list", "--modules-dir", str(SRC_MODULES_DIR), "--json"])
    listed = json.loads(capsys.readouterr().out)
    assert any(m["name"] == "wind-criteria" and m["has_skill"] for m in listed["modules"])

    # 2. Init
    main(
        [
            "module",
            "wind-criteria",
            "init",
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--state",
            str(state_file),
            "--json",
        ]
    )
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["status"] == "NEEDS_INPUT"

    # 3. Set in one round-trip
    patch = json.dumps(
        {
            "location": "Miami, FL",
            "basic_wind_speed_mph": 175.0,
            "exposure_category": "D",
            "risk_category": "II",
            "isolated_hill_or_escarpment": False,
            "use_conservative_ke": True,
            "enclosure_classification": "enclosed",
        }
    )
    main(
        [
            "module",
            "wind-criteria",
            "set",
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--state",
            str(state_file),
            "--patch",
            patch,
            "--source",
            "user_confirmed",
            "--json",
        ]
    )
    set_out = json.loads(capsys.readouterr().out)
    assert set_out["status"] == "COMPLETE"
    assert set_out["outputs"]["basic_wind_speed_mph"] == 175.0
    assert set_out["outputs"]["exposure_category"] == "D"

    # 4. Trace (JSON and human table)
    main(
        [
            "module",
            "wind-criteria",
            "trace",
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--state",
            str(state_file),
            "--json",
        ]
    )
    trace_out = json.loads(capsys.readouterr().out)
    assert trace_out["status"] == "COMPLETE"
    assert len(trace_out["trace"]) == 4

    # 5. Skill print & sync
    main(["module", "wind-criteria", "skill", "--modules-dir", str(SRC_MODULES_DIR)])
    assert "Wind Load Criteria" in capsys.readouterr().out

    main(
        [
            "skills",
            "sync",
            "--target",
            "gemini",
            "--dest",
            str(tmp_path),
            "--modules-dir",
            str(SRC_MODULES_DIR),
            "--json",
        ]
    )
    sync_out = json.loads(capsys.readouterr().out)
    assert any(item["module"] == "wind-criteria" for item in sync_out["installed"])
    assert (tmp_path / ".gemini" / "skills" / "wind-criteria" / "SKILL.md").exists()
