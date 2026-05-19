from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def _load_validation_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "goal_trace_validation.py"
    spec = importlib.util.spec_from_file_location("goal_trace_validation", script_path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_goal_trace_validation_report_covers_core_scenarios():
    module = _load_validation_module()

    report = module.run_validation()

    assert report["schema_version"] == 1
    assert report["scenario_count"] >= 3

    scenarios = {scenario["name"]: scenario for scenario in report["scenarios"]}
    assert {"simple_scope", "missing_evidence_to_done", "active_goal_mismatch"} <= set(scenarios)

    for scenario in scenarios.values():
        assert scenario["snapshots"]
        for snapshot in scenario["snapshots"]:
            trace = snapshot["trace"]
            assert trace["trace_version"] == 1
            assert trace["session_id"]
            assert trace["status"] in {"active", "done", "paused", "none"}

    simple = scenarios["simple_scope"]
    assert simple["snapshots"][-1]["trace"]["scope"] == "simple"
    assert simple["snapshots"][-1]["trace"]["checklist"]["total"] <= 3

    missing = scenarios["missing_evidence_to_done"]
    assert any(
        snapshot["trace"]["missing_evidence"] == 1
        for snapshot in missing["snapshots"]
    )
    assert missing["snapshots"][-1]["trace"]["status"] == "done"

    mismatch = scenarios["active_goal_mismatch"]
    mismatch_trace = mismatch["snapshots"][-1]["trace"]
    assert mismatch_trace["status"] == "active"
    assert mismatch_trace["active_goal_mismatches"] >= 1
    assert mismatch_trace["last_mismatch_cited_session"] == "normal-task-validation"


def test_goal_trace_validation_report_is_json_serializable_and_sanitized():
    module = _load_validation_module()

    encoded = json.dumps(module.run_validation(), sort_keys=True)

    assert "OPENAI_API_KEY" not in encoded
    assert ".env" not in encoded
    assert ".ssh" not in encoded
    assert "normal-task-validation" in encoded
