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


def test_goal_evidence_plugin_registers_hook_with_plugin_manager():
    from hermes_cli import plugins as plugins_mod

    assert "goal_external_evidence" in plugins_mod.VALID_HOOKS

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
