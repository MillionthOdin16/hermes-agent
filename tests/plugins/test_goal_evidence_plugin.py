from hermes_cli import plugins as plugins_mod


def test_goal_evidence_plugin_registers_hook_with_plugin_manager():
    assert "goal_external_evidence" in plugins_mod.VALID_HOOKS

