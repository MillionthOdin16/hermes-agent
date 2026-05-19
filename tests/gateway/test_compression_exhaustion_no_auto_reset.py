"""Blocked context recovery must not silently reset gateway sessions."""

import ast
import inspect
import textwrap


def _context_recovery_blocks():
    from gateway.run import GatewayRunner

    tree = ast.parse(textwrap.dedent(inspect.getsource(GatewayRunner._handle_message_with_agent)))
    blocks = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = ast.unparse(node.test)
        if "context_recovery_blocked" in test or "compression_exhausted" in test:
            blocks.append(node)
    return blocks


def test_context_recovery_blocked_does_not_call_reset_session():
    """The user must choose /new or /reset; overflow recovery cannot do it."""

    blocks = _context_recovery_blocks()
    assert blocks
    for block in blocks:
        for node in ast.walk(block):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr != "reset_session"


def test_context_recovery_notice_does_not_claim_auto_reset():
    from gateway.run import GatewayRunner

    source = inspect.getsource(GatewayRunner._handle_message_with_agent)
    assert "context_recovery_blocked" in source
    assert "Session auto-reset" not in source
    assert "The session was not reset" in source


def test_compression_rollover_forwards_context_engine_runtime_metadata():
    from agent import conversation_compression

    source = inspect.getsource(conversation_compression.compress_context)
    rollover_call = source[source.index("boundary_reason=\"compression\""):]
    assert "platform=agent.platform" in rollover_call
    assert "model=getattr(agent, \"model\", \"\")" in rollover_call
    assert "provider=getattr(agent, \"provider\", \"\")" in rollover_call
    assert "context_length=getattr(agent.context_compressor, \"context_length\", 0)" in rollover_call
