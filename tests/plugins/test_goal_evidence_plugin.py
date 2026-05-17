from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_goal_evidence_plugin():
    plugin_path = Path(__file__).resolve().parents[2] / "plugins" / "goal_evidence" / "basic" / "__init__.py"
    spec = importlib.util.spec_from_file_location("goal_evidence_basic", plugin_path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_goal_evidence_plugin_extracts_test_and_artifact_evidence():
    plugin = _load_goal_evidence_plugin()

    payloads = plugin.collect_goal_external_evidence(
        session_id="sid",
        goal="verify report",
        final_response=(
            "Verification complete.\n"
            "Command: venv/bin/pytest tests/hermes_cli/test_goals.py -q\n"
            "3 passed in 1.02s\n"
            "Artifact: /tmp/goal-report.json\n"
            "Secret path: /home/opc/.env"
        ),
        messages=[],
    )

    assert [p["evidence_type"] for p in payloads] == ["test_result", "file_artifact"]
    assert payloads[0]["result_summary"] == "3 passed"
    assert payloads[0]["command"] == "venv/bin/pytest tests/hermes_cli/test_goals.py -q"
    assert "/tmp/goal-report.json" in payloads[1]["artifact_paths"]
    assert "/home/opc/.env" in payloads[1]["artifact_paths"]


def test_goal_evidence_plugin_registers_hook_with_plugin_manager():
    from hermes_cli import plugins as plugins_mod

    plugins_mod._plugin_manager = plugins_mod.PluginManager()
    plugins_mod.discover_plugins(force=True)

    results = plugins_mod.invoke_hook(
        "goal_external_evidence",
        session_id="sid",
        goal="verify report",
        final_response="Command: pytest -q\n1 passed in 0.11s",
        messages=[],
    )

    assert results
    flattened = []
    for result in results:
        if isinstance(result, list):
            flattened.extend(result)
    assert any(payload.get("evidence_type") == "test_result" for payload in flattened)
