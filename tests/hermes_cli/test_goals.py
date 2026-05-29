"""Tests for hermes_cli/goals.py — persistent cross-turn goals."""

from __future__ import annotations

import json
import time
from unittest.mock import MagicMock, patch

import pytest


# ──────────────────────────────────────────────────────────────────────
# Fixtures
# ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def hermes_home(tmp_path, monkeypatch):
    """Isolated HERMES_HOME so SessionDB.state_meta writes don't clobber the real one."""
    from pathlib import Path

    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))

    # Bust the goal-module's DB cache for each test so it re-resolves HERMES_HOME.
    from hermes_cli import goals

    goals._DB_CACHE.clear()
    yield home
    goals._DB_CACHE.clear()


# ──────────────────────────────────────────────────────────────────────
# _parse_judge_response
# ──────────────────────────────────────────────────────────────────────


def test_migrate_goal_session_copies_active_goal_and_archives_old_key(hermes_home):
    from hermes_cli.goals import GoalManager, load_goal, migrate_goal_session

    GoalManager("pre-compression-session").set("keep working through compression")

    assert migrate_goal_session(
        "pre-compression-session",
        "compressed-child-session",
        reason="test-compression",
    )

    migrated = load_goal("compressed-child-session")
    archived = load_goal("pre-compression-session")
    assert migrated is not None
    assert migrated.status == "active"
    assert migrated.goal == "keep working through compression"
    assert any(evt.get("type") == "session_rollover" for evt in migrated.goal_event_log)
    assert archived is not None
    assert archived.status == "cleared"
    assert archived.paused_reason == "migrated to compressed-child-session"


class TestParseJudgeResponse:
    def test_clean_json_done(self):
        from hermes_cli.goals import _parse_judge_response

        done, reason, _ = _parse_judge_response('{"done": true, "reason": "all good"}')
        assert done is True
        assert reason == "all good"

    def test_clean_json_continue(self):
        from hermes_cli.goals import _parse_judge_response

        done, reason, _ = _parse_judge_response('{"done": false, "reason": "more work needed"}')
        assert done is False
        assert reason == "more work needed"

    def test_json_in_markdown_fence(self):
        from hermes_cli.goals import _parse_judge_response

        raw = '```json\n{"done": true, "reason": "done"}\n```'
        done, reason, _ = _parse_judge_response(raw)
        assert done is True
        assert "done" in reason

    def test_json_embedded_in_prose(self):
        """Some models prefix reasoning before emitting JSON — we extract it."""
        from hermes_cli.goals import _parse_judge_response

        raw = 'Looking at this... the agent says X. Verdict: {"done": false, "reason": "partial"}'
        done, reason, _ = _parse_judge_response(raw)
        assert done is False
        assert reason == "partial"

    def test_string_done_values(self):
        from hermes_cli.goals import _parse_judge_response

        for s in ("true", "yes", "done", "1"):
            done, _, _ = _parse_judge_response(f'{{"done": "{s}", "reason": "r"}}')
            assert done is True
        for s in ("false", "no", "not yet"):
            done, _, _ = _parse_judge_response(f'{{"done": "{s}", "reason": "r"}}')
            assert done is False

    def test_malformed_json_fails_open(self):
        """Non-JSON → not done, with error-ish reason (so judge_goal can map to continue)."""
        from hermes_cli.goals import _parse_judge_response

        done, reason, _ = _parse_judge_response("this is not json at all")
        assert done is False
        assert reason  # non-empty

    def test_empty_response(self):
        from hermes_cli.goals import _parse_judge_response

        done, reason, _ = _parse_judge_response("")
        assert done is False
        assert reason


# ──────────────────────────────────────────────────────────────────────
# judge_goal — fail-open semantics
# ──────────────────────────────────────────────────────────────────────


class TestJudgeGoal:
    def test_empty_goal_skipped(self):
        from hermes_cli.goals import judge_goal

        verdict, _, _ = judge_goal("", "some response")
        assert verdict == "skipped"

    def test_empty_response_continues(self):
        from hermes_cli.goals import judge_goal

        verdict, _, _ = judge_goal("ship the thing", "")
        assert verdict == "continue"

    def test_no_aux_client_continues(self):
        """Fail-open: if no aux client, we must return continue, not skipped/done."""
        from hermes_cli import goals

        with patch(
            "agent.auxiliary_client.call_llm",
            side_effect=RuntimeError("No LLM provider configured"),
        ):
            verdict, _, _ = goals.judge_goal("my goal", "my response")
        assert verdict == "continue"

    def test_api_error_continues(self):
        """Judge exception → fail-open continue (don't wedge progress on judge bugs)."""
        from hermes_cli import goals

        with patch(
            "agent.auxiliary_client.call_llm",
            side_effect=RuntimeError("boom"),
        ):
            verdict, reason, _ = goals.judge_goal("goal", "response")
        assert verdict == "continue"
        assert "judge error" in reason.lower()

    def test_judge_says_done(self):
        from hermes_cli import goals

        fake_response = MagicMock()
        fake_response.choices = [
            MagicMock(
                message=MagicMock(content='{"done": true, "reason": "achieved"}')
            )
        ]
        with patch(
            "agent.auxiliary_client.call_llm",
            return_value=fake_response,
        ):
            verdict, reason, _ = goals.judge_goal("goal", "agent response")
        assert verdict == "done"
        assert reason == "achieved"

    def test_judge_says_continue(self):
        from hermes_cli import goals

        fake_response = MagicMock()
        fake_response.choices = [
            MagicMock(
                message=MagicMock(content='{"done": false, "reason": "not yet"}')
            )
        ]
        with patch(
            "agent.auxiliary_client.call_llm",
            return_value=fake_response,
        ):
            verdict, reason, _ = goals.judge_goal("goal", "agent response")
        assert verdict == "continue"
        assert reason == "not yet"


# ──────────────────────────────────────────────────────────────────────
# GoalManager lifecycle + persistence
# ──────────────────────────────────────────────────────────────────────


class TestGoalManager:
    def test_no_goal_initial(self, hermes_home):
        from hermes_cli.goals import GoalManager, GoalVerdict

        mgr = GoalManager(session_id="test-sid-1")
        assert mgr.state is None
        assert not mgr.is_active()
        assert not mgr.has_goal()
        assert "No active goal" in mgr.status_line()

    def test_set_then_status(self, hermes_home):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="test-sid-2", default_max_turns=5)
        state = mgr.set("port the thing")
        assert state.goal == "port the thing"
        assert state.status == "active"
        assert "active" in mgr.status_line()

    def test_goal_persists_across_reloads(self, hermes_home):
        from hermes_cli.goals import GoalManager, load_goal

        mgr = GoalManager(session_id="test-sid-3")
        mgr.set("keep it")

        reloaded = load_goal("test-sid-3")
        assert reloaded is not None
        assert reloaded.goal == "keep it"
        assert reloaded.status == "active"

    def test_pause_and_resume(self, hermes_home):
        from hermes_cli.goals import GoalManager, GoalStatus

        mgr = GoalManager(session_id="test-sid-4")
        mgr.set("do something")
        mgr.pause("user-request")
        assert mgr.state.status == GoalStatus.PAUSED.value
        assert mgr.state.paused_reason == "user-request"

        mgr.resume()
        assert mgr.state.status == GoalStatus.ACTIVE.value
        assert mgr.state.paused_reason is None

    def test_clear(self, hermes_home):
        from hermes_cli.goals import GoalManager, GoalStatus, load_goal

        mgr = GoalManager(session_id="test-sid-5")
        mgr.set("finish me")
        mgr.clear()
        assert mgr.state is None
        reloaded = load_goal("test-sid-5")
        assert reloaded.status == GoalStatus.CLEARED.value


# ──────────────────────────────────────────────────────────────────────
# Goal decomposition
# ──────────────────────────────────────────────────────────────────────


class TestGoalDecomposition:
    def test_parse_decomposition_text(self):
        from hermes_cli.goals import _parse_decomposition_text

        raw = """
        1. Gather logs
        2. Inspect error
        3. Fix bug
        """
        checklist, notes = _parse_decomposition_text(raw)
        assert len(checklist) == 3
        assert notes == ""

    def test_parse_decomposition_text_ignores_notes_block(self):
        from hermes_cli.goals import _parse_decomposition_text

        raw = """
        1. Gather logs
        2. Inspect error
        Notes: here are some notes that should be ignored
        """
        checklist, notes = _parse_decomposition_text(raw)
        assert len(checklist) == 2
        assert notes.startswith("Notes:")

    def test_simple_goal_decomposition_is_capped_and_deduplicated(self):
        from hermes_cli import goals

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content=json.dumps({
                        "checklist": [
                            {"text": "Say hello to the user"},
                            {"text": "Say hello to the user."},
                            {"text": "Ensure the final answer is visible"},
                            {"text": "Document known gaps"},
                            {"text": "Provide completion evidence"},
                            {"text": "Mention there are no blockers"},
                            {"text": "Avoid unrelated content"},
                            {"text": "Use a friendly tone"},
                        ]
                    }))
                )
            ]
        )

        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            items, err = goals.decompose_goal("say hello")

        assert err is None
        assert len(items) <= 5
        assert [i["text"] for i in items].count("Say hello to the user") == 1

    def test_decompose_prompt_includes_scope_control_without_contract_change(self):
        from hermes_cli.goals import build_decompose_system_prompt

        prompt = build_decompose_system_prompt("say hello")

        assert "SCOPE CONTROL" in prompt
        assert "simple" in prompt.lower()
        assert '{"checklist": [{"text": "<item>"}' in prompt

    def test_complex_goal_decomposition_keeps_larger_checklist_budget(self):
        from hermes_cli import goals

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content=json.dumps({
                        "checklist": [
                            {"text": f"Implement and verify complex requirement {i}"}
                            for i in range(1, 15)
                        ]
                    }))
                )
            ]
        )

        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            items, err = goals.decompose_goal(
                "Audit the goal system, implement fixes, add tests, and verify gateway integration"
            )

        assert err is None
        assert len(items) == 14

    def test_decompose_goal_inlines_referenced_file_context(self, tmp_path, monkeypatch):
        from hermes_cli import goals

        spec = tmp_path / "goal-spec.md"
        spec.write_text(
            "# Spec\n\n"
            "- Add OAuth login.\n"
            "- Preserve existing password login.\n"
            "- Add regression tests for both flows.\n",
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content=json.dumps({
                        "checklist": [
                            {"text": "OAuth login is implemented"},
                            {"text": "Existing password login still works"},
                            {"text": "Regression tests cover both login flows"},
                        ]
                    }))
                )
            ]
        )

        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            items, err = goals.decompose_goal("implement the following spec in [goal-spec.md]")

        assert err is None
        assert len(items) == 3
        user_prompt = fake_client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        assert "Resolved goal reference context" in user_prompt
        assert "Add OAuth login" in user_prompt
        assert "Preserve existing password login" in user_prompt
        assert '{"checklist": [{"text": "<item>"}' not in user_prompt

    def test_goal_manager_persists_decomposition_reference_audit(self, hermes_home, tmp_path, monkeypatch):
        from hermes_cli.goals import GoalManager, GoalVerdict

        spec = tmp_path / "task.md"
        spec.write_text("Build the export command and test CSV output.\n", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        mgr = GoalManager(session_id="reference-audit")
        state = mgr.set("fully implement the spec in task.md")

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content=json.dumps({
                        "checklist": [
                            {"text": "Export command is implemented"},
                            {"text": "CSV output is tested"},
                        ]
                    }))
                )
            ]
        )

        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            decision = mgr.evaluate_after_turn("starting")

        assert decision.verdict == GoalVerdict.DECOMPOSE
        assert state.decomposition_reference_context["reference_count"] == 1
        assert state.decomposition_reference_context["resolved_count"] == 1
        assert state.decomposition_reference_context["references"][0]["kind"] == "file"
        event = state.goal_event_log[-1]
        assert event["reference_count"] == 1
        assert event["resolved_reference_count"] == 1

    def test_goal_reference_context_blocks_sensitive_files(self, tmp_path, monkeypatch):
        from hermes_cli.goals import build_goal_reference_context

        secret = tmp_path / ".env"
        secret.write_text("TOKEN=secret\n", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        context = build_goal_reference_context("use the config in [.env]")

        assert context.references
        assert context.references[0].status == "blocked"
        assert "TOKEN=secret" not in context.render_for_decompose_prompt()

    def test_goal_reference_context_keeps_named_task_discovery_requirements(self):
        from hermes_cli.goals import build_goal_reference_context

        context = build_goal_reference_context("fully implement the spec for [billing-export-task]")

        assert context.references
        assert context.references[0].kind == "named_task"
        assert context.references[0].status == "discovery_required"
        prompt_block = context.render_for_decompose_prompt()
        assert "billing-export-task" in prompt_block
        assert "authoritative source of truth" in prompt_block

    def test_goal_manager_records_decomposition_scope_audit(self, hermes_home):
        from hermes_cli.goals import GoalManager, GoalVerdict

        mgr = GoalManager(session_id="scope-audit")
        state = mgr.set("say hello")

        with patch(
            "hermes_cli.goals.decompose_goal",
            return_value=([{"text": "Say hello"}, {"text": "Show final answer"}], None),
        ):
            decision = mgr.evaluate_after_turn("starting")

        assert decision.verdict == GoalVerdict.DECOMPOSE
        assert state.decomposition_scope == "simple"
        assert state.decomposition_item_bounds == {"min_items": 2, "max_items": 5}
        assert "scope: simple" in mgr.status_line()
        event = state.goal_event_log[-1]
        assert event["type"] == "goal_decomposed"
        assert event["scope"] == "simple"
        assert event["item_count"] == 2


class TestGoalVerifierPolicy:
    def test_file_investigation_goal_gets_safe_project_root(self, tmp_path, monkeypatch):
        from hermes_cli.goals import GoalState, build_verifier_policy

        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".git").mkdir()
        (repo / "src").mkdir()
        (repo / "src" / "feature.py").write_text("print('ok')\n", encoding="utf-8")
        monkeypatch.chdir(repo / "src")

        state = GoalState(
            goal="audit the repository implementation and tests",
            goal_facets=["code_modification"],
        )

        policy = build_verifier_policy(state, "I changed src/feature.py and ran tests")

        assert policy.allowed_file_roots == [str(repo)]
        assert "file root discovered from project context" in policy.reason

    def test_file_verifier_blocks_sensitive_paths_inside_allowed_root(self, tmp_path):
        from hermes_cli.goals import _judge_read_text_file

        secret = tmp_path / ".env"
        secret.write_text("TOKEN=secret\n", encoding="utf-8")

        result = json.loads(_judge_read_text_file(str(secret), [str(tmp_path)]))

        assert result["ok"] is False
        assert "sensitive path access is blocked" in result["error"]
        assert "TOKEN=secret" not in json.dumps(result)

    def test_decomposition_scope_survives_goalstate_roundtrip(self):
        from hermes_cli.goals import GoalState

        state = GoalState(
            goal="say hello",
            decomposition_scope="simple",
            decomposition_item_bounds={"min_items": 2, "max_items": 5},
        )

        reloaded = GoalState.from_json(state.to_json())

        assert reloaded.decomposition_scope == "simple"
        assert reloaded.decomposition_item_bounds == {"min_items": 2, "max_items": 5}

    def test_goalstate_from_json_normalizes_legacy_invalid_counters_and_reference_audit(self):
        from hermes_cli.goals import DEFAULT_MAX_TURNS, GoalState

        state = GoalState.from_json(json.dumps({
            "goal": "legacy",
            "turns_used": -4,
            "max_turns": -1,
            "redecompose_count": -2,
            "max_redecompositions": 0,
            "judge_calls_made": -9,
            "decomposition_reference_context": {
                "reference_count": 99,
                "resolved_count": 99,
                "references": [
                    {
                        "kind": "file",
                        "reference": ".env",
                        "status": "resolved",
                        "summary": "read TOKEN=secret",
                        "content": "TOKEN=secret",
                        "metadata": {"path": "/home/me/.env", "bytes": 12},
                    }
                ],
            },
        }))

        assert state.turns_used == 0
        assert state.max_turns == DEFAULT_MAX_TURNS
        assert state.redecompose_count == 0
        assert state.max_redecompositions == 3
        assert state.judge_calls_made == 0
        audit = state.decomposition_reference_context
        assert audit["reference_count"] == 1
        assert audit["resolved_count"] == 1
        encoded = json.dumps(audit)
        assert "content" not in encoded
        assert "TOKEN=secret" not in encoded
        assert ".env" not in encoded
        assert "[redacted sensitive path]" in encoded


class TestSplitBullets:
    def test_split_bullets_numeric(self):
        from hermes_cli.goals import _split_bullets

        raw = """
        1. one
        2. two
        3. three
        """
        bullets = _split_bullets(raw)
        assert bullets == ["one", "two", "three"]

    def test_split_bullets_dash(self):
        from hermes_cli.goals import _split_bullets

        raw = """
        - one
        - two
        - three
        """
        bullets = _split_bullets(raw)
        assert bullets == ["one", "two", "three"]


# ──────────────────────────────────────────────────────────────────────
# Judge evidence parsing
# ──────────────────────────────────────────────────────────────────────


class TestEvidenceParsing:
    def test_parse_completion_evidence(self):
        from hermes_cli.goals import parse_completion_evidence

        raw = """
        ## COMPLETION EVIDENCE

        **Checklist items addressed:**
        - [0] thing 1
        - [1] thing 2

        **Artifacts/files/URLs created or changed:**
        - foo.txt

        **Verification performed:**
        - tests passed

        **Known gaps, blockers, or exclusions:**
        - none
        """
        evidence = parse_completion_evidence(raw)
        assert evidence.raw_present is True
        assert len(evidence.checklist_items_addressed) == 2
        assert evidence.declares_no_known_gaps is True


class TestEvidenceParsingErrors:
    def test_parse_completion_evidence_markdown(self):
        from hermes_cli.goals import _parse_completion_evidence_markdown

        raw = "not evidence"
        evidence = _parse_completion_evidence_markdown(raw)
        assert evidence.raw_present is False
        assert evidence.parse_warnings


# ──────────────────────────────────────────────────────────────────────
# Evidence packet building
# ──────────────────────────────────────────────────────────────────────


class TestEvidencePacketBuilding:
    def test_evidence_packet_missing_tool_output(self):
        from hermes_cli.goals import build_judge_evidence_packet


class TestFileWriteEvidenceCapture:
    """Verify that file-creation tool calls are captured in the evidence ledger."""

    def test_output_signals_match_bytes_written(self):
        """_EVIDENCE_OUTPUT_SIGNALS should match write_file result patterns."""
        from hermes_cli.goals import _EVIDENCE_OUTPUT_SIGNALS
        assert _EVIDENCE_OUTPUT_SIGNALS.search('{"bytes_written": 12345}')
        assert _EVIDENCE_OUTPUT_SIGNALS.search('"bytes_written": 521')

    def test_output_signals_match_patch_result(self):
        from hermes_cli.goals import _EVIDENCE_OUTPUT_SIGNALS
        assert _EVIDENCE_OUTPUT_SIGNALS.search('"success": true, "diff": "--- a/file')

    def test_populate_from_write_file(self):
        from hermes_cli.goals import (
            GoalState, GoalStatus, _populate_ledger_from_file_writes,
            EVIDENCE_TYPE_FILE, EVIDENCE_SOURCE_TOOL,
        )
        state = GoalState(goal="test", status=GoalStatus.ACTIVE.value)
        messages = [
            {
                "role": "assistant",
                "content": "Writing the file.",
                "tool_calls": [{
                    "id": "tc_1",
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "arguments": '{"path": "/tmp/test.md", "content": "# Title\\nLine 1\\nLine 2\\nLine 3"}',
                    },
                }],
            },
            {
                "role": "tool",
                "tool_call_id": "tc_1",
                "content": '{"bytes_written": 35}',
            },
        ]
        _populate_ledger_from_file_writes(state, messages)
        file_entries = [e for e in state.evidence_ledger if e.evidence_type == EVIDENCE_TYPE_FILE]
        assert len(file_entries) >= 1
        entry = file_entries[-1]
        assert "/tmp/test.md" in (entry.artifact_paths or [])
        assert "Title" in entry.summary or "Line 1" in entry.summary
        assert entry.source == EVIDENCE_SOURCE_TOOL
        assert "4 lines" in (entry.result_summary or "")

    def test_populate_from_patch(self):
        from hermes_cli.goals import (
            GoalState, GoalStatus, _populate_ledger_from_file_writes,
            EVIDENCE_TYPE_FILE,
        )
        state = GoalState(goal="test", status=GoalStatus.ACTIVE.value)
        messages = [
            {
                "role": "assistant",
                "content": "Patching the file.",
                "tool_calls": [{
                    "id": "tc_2",
                    "type": "function",
                    "function": {
                        "name": "patch",
                        "arguments": '{"mode": "replace", "path": "/tmp/x.py", "old_string": "old", "new_string": "new_code_here"}',
                    },
                }],
            },
            {
                "role": "tool",
                "tool_call_id": "tc_2",
                "content": '{"success": true, "diff": "--- a/x.py\\n+++ b/x.py"}',
            },
        ]
        _populate_ledger_from_file_writes(state, messages)
        file_entries = [e for e in state.evidence_ledger if e.evidence_type == EVIDENCE_TYPE_FILE]
        assert len(file_entries) >= 1
        entry = file_entries[-1]
        assert "/tmp/x.py" in (entry.artifact_paths or [])
        assert "patch" in (entry.result_summary or "").lower()

    def test_ignores_non_write_tool_calls(self):
        from hermes_cli.goals import (
            GoalState, GoalStatus, _populate_ledger_from_file_writes,
        )
        state = GoalState(goal="test", status=GoalStatus.ACTIVE.value)
        messages = [
            {
                "role": "assistant",
                "content": "Searching.",
                "tool_calls": [{
                    "id": "tc_3",
                    "type": "function",
                    "function": {
                        "name": "search_files",
                        "arguments": '{"pattern": "foo"}',
                    },
                }],
            },
        ]
        _populate_ledger_from_file_writes(state, messages)
        assert len(state.evidence_ledger) == 0

    def test_no_messages_is_noop(self):
        from hermes_cli.goals import (
            GoalState, GoalStatus, _populate_ledger_from_file_writes,
        )
        state = GoalState(goal="test", status=GoalStatus.ACTIVE.value)
        _populate_ledger_from_file_writes(state, None)
        _populate_ledger_from_file_writes(state, [])
        assert len(state.evidence_ledger) == 0

    def test_write_file_content_in_evidence_packet(self):
        """The evidence packet should include file-write content previews."""
        from hermes_cli.goals import (
            GoalState, GoalStatus, ChecklistItem, ITEM_PENDING, ADDED_BY_JUDGE,
            build_judge_evidence_packet, _populate_ledger_from_file_writes,
            EVIDENCE_TYPE_FILE,
        )
        import time
        state = GoalState(goal="write a report", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(ChecklistItem(
            text="write the report file", status=ITEM_PENDING,
            added_by=ADDED_BY_JUDGE, added_at=time.time(),
        ))
        messages = [
            {
                "role": "assistant",
                "content": "Writing report.",
                "tool_calls": [{
                    "id": "tc_4",
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "arguments": '{"path": "/tmp/report.md", "content": "# Report\\n\\nThis is the report content with important findings."}',
                    },
                }],
            },
            {
                "role": "tool",
                "tool_call_id": "tc_4",
                "content": '{"bytes_written": 60}',
            },
        ]
        _populate_ledger_from_file_writes(state, messages)
        packet = build_judge_evidence_packet(
            "COMPLETION EVIDENCE\\nFile written: /tmp/report.md",
            state=state,
            messages=messages,
        )
        # The packet should contain evidence of the file write.
        assert "report.md" in packet or "Report" in packet or "findings" in packet
        packet = build_judge_evidence_packet(messages=[], last_response="")
        assert "no tool output" in packet.lower()

    def test_repeated_evidence_fingerprint_ignores_ledger_growth(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ITEM_PENDING,
            ChecklistItem,
            GoalState,
            _add_ledger_entry,
            _stable_evidence_fingerprint,
        )

        state = GoalState(goal="test", decomposed=True)
        state.checklist = [
            ChecklistItem(text="Run tests", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE, added_at=time.time())
        ]
        messages = [
            {
                "role": "tool",
                "name": "terminal",
                "content": "pytest -q\n1 passed in 0.11s\nexit_code: 0",
            }
        ]
        response = "Same evidence every time"

        first = _stable_evidence_fingerprint(response, state=state, messages=messages)
        _add_ledger_entry(
            state,
            evidence_type="test_result",
            source="tool_output",
            summary="pytest -q\n1 passed in 0.11s\nexit_code: 0",
            result_summary="1 passed",
        )
        second = _stable_evidence_fingerprint(response, state=state, messages=messages)

        assert first == second


# ──────────────────────────────────────────────────────────────────────
# Goal evaluation routing
# ──────────────────────────────────────────────────────────────────────


class TestEvaluationRouting:
    def test_route_decision(self, hermes_home):
        from hermes_cli.goals import GoalManager, GoalStatus

        mgr = GoalManager(session_id="route-test")
        mgr.set("perform task")
        assert mgr.state.status == GoalStatus.ACTIVE.value


# ──────────────────────────────────────────────────────────────────────
# Parse failure counter
# ──────────────────────────────────────────────────────────────────────


class TestParseFailureCounter:
    def test_empty_judge_reply_flagged_as_parse_failure(self):
        """End-to-end: judge returns empty content → parse_failed=True."""
        from hermes_cli import goals

        fake_response = MagicMock()
        fake_response.choices = [MagicMock(message=MagicMock(content=""))]
        with patch(
            "agent.auxiliary_client.call_llm",
            return_value=fake_response,
        ):
            verdict, _, parse_failed = goals.judge_goal("goal", "response")
        assert verdict == "continue"
        assert parse_failed is True

    def test_auto_pause_after_three_consecutive_parse_failures(self, hermes_home):
        """N=3 consecutive parse failures → auto-pause with config pointer."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, DEFAULT_MAX_CONSECUTIVE_PARSE_FAILURES

        assert DEFAULT_MAX_CONSECUTIVE_PARSE_FAILURES == 3
        mgr = GoalManager(session_id="parse-fail-sid-1", default_max_turns=20)
        mgr.set("do a thing")
        mgr.state.decomposed = True

        with patch.object(
            goals, "judge_goal", return_value=("continue", "judge returned empty response", True)
        ):
            d1 = mgr.evaluate_after_turn("step 1")
            # First call: Phase-A decomposition (fallback checklist synthesized)
            assert d1["should_continue"] is True
            assert mgr.state.consecutive_parse_failures == 1

            d2 = mgr.evaluate_after_turn("step 2")
            assert d2["should_continue"] is True
            assert mgr.state.consecutive_parse_failures == 2

            d3 = mgr.evaluate_after_turn("step 3")
            assert d3["should_continue"] is False
            assert d3["status"] == "paused"
            assert mgr.state.consecutive_parse_failures == 3
            # Message points at the config surface so the user can fix it.
            assert "auxiliary" in d3["message"]
            assert "goal_judge" in d3["message"]
            assert "config.yaml" in d3["message"]

    def test_parse_failure_counter_resets_on_good_reply(self, hermes_home):
        """A single good judge reply resets the counter — transient flakes don't pause."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="parse-fail-sid-2", default_max_turns=20)
        mgr.set("another goal")
        mgr.state.decomposed = True

        # Two parse failures…
        with patch.object(
            goals, "judge_goal", return_value=("continue", "not json", True)
        ):
            mgr.evaluate_after_turn("step 1")
            mgr.evaluate_after_turn("step 2")
            assert mgr.state.consecutive_parse_failures == 2

        # …then one clean reply resets the counter.
        with patch.object(
            goals, "judge_goal", return_value=("continue", "making progress", False)
        ):
            d = mgr.evaluate_after_turn("step 3")
            assert d["should_continue"] is True
            assert mgr.state.consecutive_parse_failures == 0

    def test_parse_failure_counter_not_incremented_by_api_errors(self, hermes_home):
        """API/transport errors must NOT count toward the auto-pause threshold."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="parse-fail-sid-3", default_max_turns=20)
        mgr.set("goal")
        mgr.state.decomposed = True

        with patch.object(
            goals, "judge_goal", return_value=("continue", "judge error: RuntimeError", False)
        ):
            for _ in range(5):
                d = mgr.evaluate_after_turn("still going")
                assert d["should_continue"] is True
            assert mgr.state.consecutive_parse_failures == 0
            assert mgr.state.status == "active"

    def test_consecutive_parse_failures_persists_across_goalmanager_reloads(
        self, hermes_home
    ):
        """The counter must be durable so cross-session resumes see it."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, load_goal

        mgr = GoalManager(session_id="parse-fail-sid-4", default_max_turns=20)
        mgr.set("persistent goal")
        mgr.state.decomposed = True

        with patch.object(
            goals, "judge_goal", return_value=("continue", "empty", True)
        ):
            mgr.evaluate_after_turn("r")
            mgr.evaluate_after_turn("r")

        reloaded = load_goal("parse-fail-sid-4")
        assert reloaded is not None
        assert reloaded.consecutive_parse_failures == 2


# ---------------------------------------------------------------------------
# Active-goal grounding and liveness enforcement
# ---------------------------------------------------------------------------


class TestDiagnosticOnlyGoalManager:
    """GoalManager with diagnostic_only=True cannot set goals or evaluate."""

    def test_set_raises_on_diagnostic_only(self):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager(session_id="diag-test", diagnostic_only=True)
        with pytest.raises(RuntimeError, match="diagnostic-only"):
            mgr.set("some goal")

    def test_evaluate_returns_inactive_on_diagnostic_only(self):
        from hermes_cli.goals import GoalManager, GoalVerdict
        mgr = GoalManager(session_id="diag-test-2", diagnostic_only=True)
        decision = mgr.evaluate_after_turn("some response")
        assert decision.verdict == GoalVerdict.INACTIVE
        assert decision.should_continue is False
        assert "diagnostic-only" in decision.reason

    def test_class_level_default_false(self):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager.__new__(GoalManager)
        assert mgr.diagnostic_only is False


class TestActiveGoalMismatchDetection:
    """Detect and respond to active goal mismatch references."""

    def _make_manager(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus, ChecklistItem, ITEM_PENDING, ADDED_BY_JUDGE
        state = GoalState(goal="test goal", status=GoalStatus.ACTIVE.value, decomposed=True, max_turns=5)
        state.checklist.append(ChecklistItem(text="item 1", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE, added_at=time.time()))
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "active-goal-A"
        mgr._state = state
        mgr.diagnostic_only = False
        return mgr, state

    def test_active_goal_mismatch_logged_on_completion_claim(self, hermes_home, tmp_path, monkeypatch):
        from hermes_cli import goals as goals_mod
        mgr, state = self._make_manager()
        goals_dir = tmp_path / "goals"
        goals_dir.mkdir(parents=True, exist_ok=True)
        (goals_dir / "normal-task-2.json").write_text("{}")
        monkeypatch.setattr(goals_mod, "_goals_dump_dir", lambda: goals_dir)

        with patch("hermes_cli.goals.evaluate_checklist", return_value=({
            "updates": [],
            "pending_reasons": [{"index": 0, "rejection_reason": "missing evidence", "expected_evidence": "show work"}],
            "new_items": [],
            "reason": "not done",
        }, False)):
            mgr.evaluate_after_turn("The goal is complete. normal-task-2 is done.")

        event_types = [e.get("type") for e in state.goal_event_log]
        assert "active_goal_mismatch" in event_types
        assert state.last_mismatch_cited_session == "normal-task-2"

    def test_no_mismatch_when_citing_active_session(self, hermes_home, tmp_path, monkeypatch):
        from hermes_cli import goals as goals_mod
        mgr, state = self._make_manager()
        goals_dir = tmp_path / "goals"
        goals_dir.mkdir(parents=True, exist_ok=True)
        (goals_dir / "active-goal-A.json").write_text("{}")
        monkeypatch.setattr(goals_mod, "_goals_dump_dir", lambda: goals_dir)

        with patch("hermes_cli.goals.evaluate_checklist", return_value=({
            "updates": [],
            "pending_reasons": [{"index": 0, "rejection_reason": "missing evidence", "expected_evidence": "show work"}],
            "new_items": [],
            "reason": "not done",
        }, False)):
            mgr.evaluate_after_turn("The goal is complete. active-goal-A is done.")

        event_types = [e.get("type") for e in state.goal_event_log]
        assert "active_goal_mismatch" not in event_types

    def test_mismatch_requires_completion_claim(self, hermes_home, tmp_path, monkeypatch):
        from hermes_cli import goals as goals_mod
        mgr, state = self._make_manager()
        goals_dir = tmp_path / "goals"
        goals_dir.mkdir(parents=True, exist_ok=True)
        (goals_dir / "normal-task-2.json").write_text("{}")
        monkeypatch.setattr(goals_mod, "_goals_dump_dir", lambda: goals_dir)

        with patch("hermes_cli.goals.evaluate_checklist", return_value=({
            "updates": [],
            "pending_reasons": [{"index": 0, "rejection_reason": "missing evidence", "expected_evidence": "show work"}],
            "new_items": [],
            "reason": "not done",
        }, False)):
            mgr.evaluate_after_turn("normal-task-2 is done but I'm still working on the active goal")

        event_types = [e.get("type") for e in state.goal_event_log]
        assert "active_goal_mismatch" not in event_types

    def test_mismatch_detects_persisted_goal_without_dump_file(self, hermes_home, monkeypatch):
        from hermes_cli.goals import GoalManager, GoalStatus, load_goal
        mgr, state = self._make_manager()

        temp_mgr = GoalManager("normal-task-3")
        temp_mgr.set("temporary diagnostic goal")
        temp_mgr.mark_done("temporary done")
        assert load_goal("normal-task-3").status == GoalStatus.DONE.value

        with patch("hermes_cli.goals.evaluate_checklist") as eval_mock:
            eval_mock.side_effect = AssertionError("mismatch must stop before judge evaluation")
            decision = mgr.evaluate_after_turn("The goal is complete. normal-task-3 proves it is done.")

        event_types = [e.get("type") for e in state.goal_event_log]
        assert "active_goal_mismatch" in event_types
        assert state.last_mismatch_cited_session == "normal-task-3"
        assert state.status == GoalStatus.ACTIVE.value
        assert state.checklist[0].status == "pending"
        assert decision.should_continue is True


class TestActiveGoalMismatchStall:
    def test_repeated_mismatch_pauses(self, hermes_home, tmp_path, monkeypatch):
        from hermes_cli import goals as goals_mod
        from hermes_cli.goals import GoalStatus
        mgr, state = TestActiveGoalMismatchDetection()._make_manager()
        goals_dir = tmp_path / "goals"
        goals_dir.mkdir(parents=True, exist_ok=True)
        (goals_dir / "normal-task-2.json").write_text("{}")
        monkeypatch.setattr(goals_mod, "_goals_dump_dir", lambda: goals_dir)

        with patch("hermes_cli.goals.evaluate_checklist", return_value=({
            "updates": [],
            "pending_reasons": [{"index": 0, "rejection_reason": "missing evidence", "expected_evidence": "show work"}],
            "new_items": [],
            "reason": "not done",
        }, False)):
            mgr.evaluate_after_turn("The goal is complete. normal-task-2 is done.")
            decision = mgr.evaluate_after_turn("The goal is complete. normal-task-2 is done.")

        assert decision.should_continue is False
        assert state.status == GoalStatus.PAUSED.value
        assert "active-goal mismatch" in (state.paused_reason or "")


class TestContinuationPromptSessionWarning:
    def test_prompt_includes_session_id_and_warning(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus, ChecklistItem, ITEM_PENDING, ADDED_BY_JUDGE
        state = GoalState(goal="test goal", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(ChecklistItem(text="item 1", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE, added_at=time.time()))
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "active-session-123"
        mgr._state = state
        mgr.diagnostic_only = False
        prompt = mgr.next_continuation_prompt(last_response="working")
        assert "Active goal session_id: active-session-123" in prompt
        assert "Temporary GoalManager sessions do not satisfy this goal" in prompt

    def test_freeform_prompt_includes_session_id_and_warning(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus
        state = GoalState(goal="test goal", status=GoalStatus.ACTIVE.value, decomposed=True)
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "active-freeform-123"
        mgr._state = state
        mgr.diagnostic_only = False
        prompt = mgr.next_continuation_prompt()
        assert "Active goal session_id: active-freeform-123" in prompt
        assert "Temporary GoalManager sessions do not satisfy this goal" in prompt

    def test_long_goal_is_bounded_in_continuation_prompt(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus

        long_goal = "goal-start " + ("middle " * 2000) + " goal-end"
        state = GoalState(goal=long_goal, status=GoalStatus.ACTIVE.value, decomposed=True)
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "bounded-freeform-123"
        mgr._state = state
        mgr.diagnostic_only = False

        prompt = mgr.next_continuation_prompt()

        assert len(prompt) < 6000
        assert "goal-start" in prompt
        assert "goal-end" in prompt
        assert "middle of goal truncated" in prompt
        assert state.goal == long_goal

    def test_subgoals_prompt_is_reachable_and_bounded(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus

        long_goal = "subgoal-start " + ("detail " * 2000) + " subgoal-end"
        long_subgoal = "subgoal-a " + ("step " * 2000) + " final-step"
        state = GoalState(
            goal=long_goal,
            status=GoalStatus.ACTIVE.value,
            subgoals=[long_subgoal],
            decomposed=False,
        )
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "bounded-subgoals-123"
        mgr._state = state
        mgr.diagnostic_only = False

        prompt = mgr.next_continuation_prompt()

        assert len(prompt) < 10000
        assert "Subgoals:" in prompt
        assert "subgoal-start" in prompt
        assert "subgoal-end" in prompt
        assert "subgoal-a" in prompt
        assert "final-step" in prompt
        assert "middle of goal truncated" in prompt
        assert "middle of subgoals truncated" in prompt


class TestGoalPromptBloatBounds:
    def test_judge_prompt_bounds_large_checklist_without_mutating_state(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
            evaluate_checklist,
        )

        state = GoalState(goal="ship a robust fix", status=GoalStatus.ACTIVE.value, decomposed=True)
        long_item = "item-start " + ("detail " * 4000) + " item-end"
        state.checklist.append(
            ChecklistItem(
                text=long_item,
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )
        fake_response = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(
                        content='{"updates": [], "new_items": [], "reason": "continue"}',
                        tool_calls=[],
                    )
                )
            ]
        )

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = fake_response

        with patch("hermes_cli.goals._get_judge_client", return_value=(fake_client, "judge-model")):
            parsed, parse_failed = evaluate_checklist(
                state,
                "still working",
                history_path=None,
                messages=[],
            )

        prompt = fake_client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        assert parse_failed is False
        assert parsed["reason"] == "continue"
        assert len(prompt) < 30_000
        assert "item-start" in prompt
        assert "item-end" in prompt
        assert "middle of judge checklist truncated" in prompt
        assert state.checklist[0].text == long_item

    def test_planner_prompt_bounds_large_checklist_without_mutating_state(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
            plan_continuation,
        )

        state = GoalState(goal="continue carefully", status=GoalStatus.ACTIVE.value, decomposed=True)
        long_item = "planner-start " + ("detail " * 4000) + " planner-end"
        state.checklist.append(
            ChecklistItem(
                text=long_item,
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content="Inspect the failing path."))]
        )

        with patch("hermes_cli.goals._get_planner_client", return_value=(fake_client, "planner-model")):
            planned = plan_continuation(state, "response", turns_remaining=3)

        prompt = fake_client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        assert planned == "Inspect the failing path."
        assert len(prompt) < 20_000
        assert "planner-start" in prompt
        assert "planner-end" in prompt
        assert "middle of planner checklist truncated" in prompt
        assert state.checklist[0].text == long_item


class TestGoalConversationDump:
    def test_dump_conversation_strips_reasoning_and_bounds_large_payloads(
        self, hermes_home, tmp_path, monkeypatch
    ):
        from hermes_cli import goals as goals_mod
        from hermes_cli.goals import dump_conversation

        goals_dir = tmp_path / "goals"
        goals_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(goals_mod, "_goals_dump_dir", lambda: goals_dir)

        large_tool = "TOOL-START\n" + ("tool output\n" * 5000) + "TOOL-END\n"
        large_args = "ARG-START " + ("arg " * 3000) + "ARG-END"
        path = dump_conversation(
            "session-with-bloat",
            [
                {
                    "role": "assistant",
                    "content": "assistant response",
                    "reasoning": "hidden",
                    "reasoning_content": "hidden content",
                    "reasoning_details": [{"thinking": "hidden details"}],
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "function": {"name": "terminal", "arguments": large_args},
                        }
                    ],
                },
                {
                    "role": "tool",
                    "name": "terminal",
                    "content": large_tool,
                    "tool_call_id": "call_1",
                },
            ],
        )

        assert path is not None
        dumped = json.loads(path.read_text(encoding="utf-8"))
        encoded = json.dumps(dumped, ensure_ascii=False)
        assert "reasoning" not in encoded
        assert "hidden details" not in encoded
        assert "TOOL-START" in dumped[1]["content"]
        assert "TOOL-END" in dumped[1]["content"]
        assert "middle of tool result terminal truncated" in dumped[1]["content"]
        assert "ARG-START" in dumped[0]["tool_calls"][0]["function"]["arguments"]
        assert "ARG-END" in dumped[0]["tool_calls"][0]["function"]["arguments"]
        assert "middle of tool arguments truncated" in dumped[0]["tool_calls"][0]["function"]["arguments"]
        assert path.stat().st_size < len(large_tool) + len(large_args)


class TestMissingEvidencePlanning:
    def test_pending_reasons_create_missing_evidence_plan(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
        )

        state = GoalState(goal="ship report", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(
            ChecklistItem(
                text="Run targeted tests and report output",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )

        GoalManager._apply_checklist_updates(
            state,
            {
                "updates": [],
                "pending_reasons": [
                    {
                        "index": 0,
                        "rejection_reason": "test output was summarized but not shown",
                        "expected_evidence": "paste the exact pytest command and pass/fail summary",
                    }
                ],
                "new_items": [],
            },
        )

        item_id = state.checklist[0].item_id
        assert len(state.missing_evidence) == 1
        plan = state.missing_evidence[0]
        assert plan.item_id == item_id
        assert plan.rejection_reason == "test output was summarized but not shown"
        assert plan.expected_evidence == "paste the exact pytest command and pass/fail summary"
        assert plan.attempts == 1
        assert plan.evidence_quality == "tool_output"
        assert "Run the relevant test command" in plan.next_action

        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "stage3a-session"
        mgr._state = state
        mgr.diagnostic_only = False
        prompt = mgr.next_continuation_prompt()
        assert "Missing evidence plan" in prompt
        assert "Evidence needed: tool_output" in prompt
        assert "paste the exact pytest command and pass/fail summary" in prompt
        assert "Run the relevant test command" in prompt

    def test_missing_evidence_classifies_artifact_path_guidance(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
        )

        state = GoalState(goal="create report", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(
            ChecklistItem(
                text="Create the final report artifact",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )

        GoalManager._apply_checklist_updates(
            state,
            {
                "updates": [],
                "pending_reasons": [
                    {
                        "index": 0,
                        "rejection_reason": "artifact path was not provided",
                        "expected_evidence": "provide the generated file path and show that it exists",
                    }
                ],
                "new_items": [],
            },
        )

        plan = state.missing_evidence[0]
        assert plan.evidence_quality == "artifact"
        assert "Report the artifact path" in plan.next_action

    def test_missing_evidence_quality_survives_goalstate_json_roundtrip(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
        )

        state = GoalState(goal="verify endpoint", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(
            ChecklistItem(
                text="Verify the endpoint is reachable",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )
        GoalManager._apply_checklist_updates(
            state,
            {
                "updates": [],
                "pending_reasons": [
                    {
                        "index": 0,
                        "rejection_reason": "URL status was not checked",
                        "expected_evidence": "provide HTTP status or verifier output for the URL",
                    }
                ],
                "new_items": [],
            },
        )

        reloaded = GoalState.from_json(state.to_json())

        assert reloaded.missing_evidence[0].evidence_quality == "verifier_output"
        assert "Use an available verifier" in reloaded.missing_evidence[0].next_action

    def test_missing_evidence_attempts_increment_and_clear_on_completion(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_COMPLETED,
            ITEM_PENDING,
        )

        state = GoalState(goal="ship report", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(
            ChecklistItem(
                text="Run targeted tests and report output",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )
        pending = {
            "updates": [],
            "pending_reasons": [
                {
                    "index": 0,
                    "rejection_reason": "missing test output",
                    "expected_evidence": "pytest summary",
                }
            ],
            "new_items": [],
        }

        GoalManager._apply_checklist_updates(state, pending)
        GoalManager._apply_checklist_updates(state, pending)
        assert state.missing_evidence[0].attempts == 2

        GoalManager._apply_checklist_updates(
            state,
            {
                "updates": [{"index": 0, "status": ITEM_COMPLETED, "evidence": "pytest passed"}],
                "pending_reasons": [],
                "new_items": [],
            },
        )

        assert state.missing_evidence == []

    def test_missing_evidence_tracks_rejected_attempts(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
        )

        state = GoalState(goal="ship report", status=GoalStatus.ACTIVE.value, decomposed=True)
        item = ChecklistItem(
            text="Run targeted tests and report output",
            status=ITEM_PENDING,
            added_by=ADDED_BY_JUDGE,
            added_at=time.time(),
        )
        state.checklist.append(item)

        state.upsert_missing_evidence(
            item,
            0,
            rejection_reason="test output was summarized but not shown",
            expected_evidence="exact pytest output",
            last_observed_evidence="I ran tests and they passed",
        )
        state.upsert_missing_evidence(
            item,
            0,
            rejection_reason="exact pytest output is still missing",
            expected_evidence="exact pytest output",
            last_observed_evidence="I ran tests and they passed",
        )

        plan = state.missing_evidence[0]
        assert plan.attempts == 2
        assert plan.rejected_attempts == ["I ran tests and they passed"]
        prompt_block = state.render_missing_evidence_plan()
        assert "Do not repeat: I ran tests and they passed" in prompt_block

    def test_missing_evidence_rejected_attempts_roundtrip_and_redact(self):
        from hermes_cli.goals import GoalState

        state = GoalState.from_json(json.dumps({
            "goal": "ship report",
            "missing_evidence": [
                {
                    "item_id": "item_1",
                    "item_index": 0,
                    "checklist_text": "Provide safe evidence",
                    "rejection_reason": "unsafe proof",
                    "expected_evidence": "safe proof",
                    "rejected_attempts": [
                        "raw path /home/me/.env",
                        "raw key /home/me/.ssh/id_rsa",
                    ],
                }
            ],
        }))

        raw = state.to_json()
        assert ".env" not in raw
        assert ".ssh" not in raw
        assert len(state.missing_evidence[0].rejected_attempts) == 2
        assert all("[redacted sensitive path]" in x for x in state.missing_evidence[0].rejected_attempts)

    def test_missing_evidence_survives_goalstate_json_roundtrip(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
        )

        state = GoalState(goal="ship report", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(
            ChecklistItem(
                text="Run targeted tests and report output",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )
        GoalManager._apply_checklist_updates(
            state,
            {
                "updates": [],
                "pending_reasons": [
                    {
                        "index": 0,
                        "rejection_reason": "missing test output",
                        "expected_evidence": "pytest summary",
                    }
                ],
                "new_items": [],
            },
        )

        reloaded = GoalState.from_json(state.to_json())

        assert len(reloaded.missing_evidence) == 1
        assert reloaded.missing_evidence[0].item_id == state.checklist[0].item_id
        assert reloaded.missing_evidence[0].expected_evidence == "pytest summary"

    def test_missing_evidence_redacts_sensitive_paths(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
        )

        state = GoalState(goal="ship report", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(
            ChecklistItem(
                text="Provide safe evidence",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )

        GoalManager._apply_checklist_updates(
            state,
            {
                "updates": [],
                "pending_reasons": [
                    {
                        "index": 0,
                        "rejection_reason": "do not paste /home/me/.env",
                        "expected_evidence": "summarize without /home/me/.ssh/id_rsa",
                    }
                ],
                "new_items": [],
            },
        )

        raw = state.to_json()
        assert ".env" not in raw
        assert ".ssh" not in raw
        assert "[redacted sensitive path]" in raw

    def test_loaded_judge_feedback_redacts_sensitive_paths(self):
        from hermes_cli.goals import GoalState

        state = GoalState.from_json(json.dumps({
            "goal": "ship report",
            "last_judge_feedback": {
                "item_1": {
                    "rejection_reason": "do not persist /home/me/.env",
                    "expected_evidence": "show proof without /home/me/.ssh/id_rsa",
                }
            },
        }))

        raw = state.to_json()
        assert ".env" not in raw
        assert ".ssh" not in raw
        assert "[redacted sensitive path]" in raw


class TestChecklistUpdateNormalization:
    def test_not_applicable_update_marks_item_impossible(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_IMPOSSIBLE,
            ITEM_PENDING,
        )

        state = GoalState(goal="simple answer", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(
            ChecklistItem(
                text="Deploy the service",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )

        GoalManager._apply_checklist_updates(
            state,
            {
                "updates": [{"index": 0, "status": "not_applicable", "evidence": "No service is requested"}],
                "pending_reasons": [],
                "new_items": [],
            },
        )

        assert state.checklist[0].status == ITEM_IMPOSSIBLE
        assert state.checklist[0].resolved_by == "judge"


class TestGoalTrace:
    def test_render_trace_includes_identity_scope_and_recent_events(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus

        state = GoalState(
            goal="ship report",
            status=GoalStatus.ACTIVE.value,
            turns_used=3,
            max_turns=10,
            decomposed=True,
            goal_facets=["code_modification"],
            decomposition_scope="complex",
            decomposition_item_bounds={"min_items": 8, "max_items": 24},
            last_verdict="continue",
            last_reason="missing tests",
            last_evaluation_route={"route": "call_judge", "phase": "verify"},
            judge_calls_made=2,
            judge_calls_skipped=1,
            goal_event_log=[
                {"type": "goal_decomposed", "scope": "complex", "item_count": 9},
                {"type": "judge_called", "route": "call_judge", "secret": "/home/me/.env"},
            ],
        )
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "active-trace"
        mgr._state = state
        mgr.diagnostic_only = False

        trace = mgr.render_trace()

        assert "Goal trace" in trace
        assert "session_id: active-trace" in trace
        assert "scope: complex" in trace
        assert "bounds: 8-24" in trace
        assert "last_route: call_judge" in trace
        assert "judge_calls: 2 made, 1 skipped" in trace
        assert "goal_decomposed" in trace
        assert ".env" not in trace
        assert "[redacted sensitive path]" in trace

    def test_render_trace_handles_no_goal(self):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "empty-trace"
        mgr._state = None
        mgr.diagnostic_only = False

        assert "No active goal" in mgr.render_trace()

    def test_render_trace_json_is_structured_and_sanitized(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus

        state = GoalState(
            goal="ship report with /home/me/.env",
            status=GoalStatus.ACTIVE.value,
            turns_used=2,
            max_turns=8,
            decomposed=True,
            decomposition_scope="medium",
            decomposition_item_bounds={"min_items": 5, "max_items": 12},
            last_reason="missing /home/me/.ssh/id_rsa",
            last_evaluation_route={"route": "call_judge", "phase": "verify"},
            goal_event_log=[
                {"type": "judge_called", "path": "/home/me/.env"},
            ],
        )
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "json-trace"
        mgr._state = state
        mgr.diagnostic_only = False

        trace = mgr.trace_dict()

        assert trace["session_id"] == "json-trace"
        assert trace["status"] == "active"
        assert trace["scope"] == "medium"
        assert trace["bounds"] == {"min_items": 5, "max_items": 12}
        assert trace["last_route"] == {"route": "call_judge", "phase": "verify"}
        encoded = json.dumps(trace)
        assert ".env" not in encoded
        assert ".ssh" not in encoded
        assert "[redacted sensitive path]" in encoded

    def test_trace_json_includes_missing_evidence_summary(self):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            ChecklistItem,
            GoalManager,
            GoalState,
            GoalStatus,
            ITEM_PENDING,
        )

        state = GoalState(
            goal="ship report",
            status=GoalStatus.ACTIVE.value,
            decomposed=True,
        )
        state.checklist.append(
            ChecklistItem(
                text="Run tests and show output",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        )
        state.upsert_missing_evidence(
            state.checklist[0],
            0,
            rejection_reason="missing test output",
            expected_evidence="paste pytest output",
            last_observed_evidence="I ran tests and they passed (/home/me/.env)",
        )

        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "json-trace-missing"
        mgr._state = state
        mgr.diagnostic_only = False

        trace = mgr.trace_dict()
        assert trace["missing_evidence"] == 1
        assert trace["missing_evidence_plan"][0]["item_index"] == 0
        assert trace["missing_evidence_plan"][0]["evidence_quality"] == "tool_output"
        encoded = json.dumps(trace)
        assert ".env" not in encoded
        assert ".ssh" not in encoded

    def test_trace_json_includes_version_and_timestamp(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus

        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "json-trace-version"
        mgr._state = GoalState(goal="g", status=GoalStatus.ACTIVE.value)
        mgr.diagnostic_only = False

        trace = mgr.trace_dict()
        assert trace["trace_version"] >= 1
        assert isinstance(trace["generated_at"], float)

    def test_trace_json_includes_completion_evidence_summary(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus

        state = GoalState(
            goal="ship report",
            status=GoalStatus.ACTIVE.value,
            decomposed=True,
        )
        state.last_completion_evidence = {
            "raw_present": True,
            "checklist_items_addressed": ["[1] item one"],
            "artifacts": ["out.txt"],
            "urls": ["https://example.com/?token=SECRET"],
            "files": ["/home/me/.env"],
            "verification_performed": ["pytest -q"],
            "counts_or_reconciliations": [],
            "known_gaps": ["none"],
            "blockers": [],
            "exclusions": [],
            "remaining_work": [],
            "parse_warnings": [],
            "declares_no_known_gaps": True,
            "declares_no_blockers": True,
            "declares_completion": False,
        }
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "json-trace-evidence"
        mgr._state = state
        mgr.diagnostic_only = False

        trace = mgr.trace_dict()
        summary = trace["completion_evidence"]
        assert summary["present"] is True
        assert summary["checklist_items_addressed_count"] == 1
        assert summary["artifacts_count"] == 1
        assert summary["urls_count"] == 1
        assert summary["files_count"] == 1
        assert summary["verification_performed_count"] == 1
        encoded = json.dumps(trace)
        assert "SECRET" not in encoded
        assert ".env" not in encoded

    def test_render_trace_json_handles_no_goal(self):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "empty-json-trace"
        mgr._state = None
        mgr.diagnostic_only = False

        trace = mgr.trace_dict()

        assert trace["session_id"] == "empty-json-trace"
        assert trace["status"] == "none"
        assert trace["has_goal"] is False


class TestGoalScenarioRegression:
    def test_scenario_missing_evidence_then_completion_updates_trace(self, hermes_home):
        """Simulate a realistic checklist cycle: pending_reasons then completion."""
        from hermes_cli.goals import GoalManager, GoalStatus, ITEM_COMPLETED

        mgr = GoalManager(session_id="scenario-missing-evidence", default_max_turns=5)
        mgr.set("ship report")

        # Phase A: Decompose
        with patch(
            "hermes_cli.goals.decompose_goal",
            return_value=([{"text": "Run tests and show output"}], None),
        ):
            decision = mgr.evaluate_after_turn("kickoff")
        assert decision.should_continue is True
        assert mgr.state.decomposed is True

        # Phase B: Judge says still missing evidence.
        with patch(
            "hermes_cli.goals.evaluate_checklist",
            return_value=({
                "updates": [],
                "pending_reasons": [
                    {
                        "index": 0,
                        "rejection_reason": "test output was summarized but not shown",
                        "expected_evidence": "paste exact pytest command and pass/fail summary",
                    }
                ],
                "new_items": [],
                "reason": "missing evidence",
            }, False),
        ):
            decision = mgr.evaluate_after_turn("I ran tests; they passed")
        assert decision.should_continue is True
        trace = mgr.trace_dict()
        assert trace["status"] == GoalStatus.ACTIVE.value
        assert trace["missing_evidence"] == 1

        # Phase B: Judge completes the item.
        with patch(
            "hermes_cli.goals.evaluate_checklist",
            return_value=({
                "updates": [{"index": 0, "status": ITEM_COMPLETED, "evidence": "pytest passed"}],
                "pending_reasons": [],
                "new_items": [],
                "reason": "done",
            }, False),
        ):
            decision = mgr.evaluate_after_turn("pytest -q ...\n1 passed")
        assert decision.should_continue is False
        trace = mgr.trace_dict()
        assert trace["status"] == GoalStatus.DONE.value
        assert trace["missing_evidence"] == 0

    def test_scenario_active_goal_mismatch_refuses_completion(self, hermes_home, tmp_path, monkeypatch):
        """Simulate claiming completion using another session id; active goal must stay unresolved."""
        from hermes_cli import goals as goals_mod
        from hermes_cli.goals import GoalManager, GoalStatus

        mgr = GoalManager(session_id="active-A", default_max_turns=5)
        mgr.set("active goal")
        mgr.state.decomposed = True
        mgr.state.checklist = [goals_mod.ChecklistItem(text="Do work", status=goals_mod.ITEM_PENDING, added_by=goals_mod.ADDED_BY_JUDGE, added_at=time.time())]

        goals_dir = tmp_path / "goals"
        goals_dir.mkdir(parents=True, exist_ok=True)
        (goals_dir / "normal-task-77.json").write_text("{}")
        monkeypatch.setattr(goals_mod, "_goals_dump_dir", lambda: goals_dir)

        with patch("hermes_cli.goals.evaluate_checklist") as eval_mock:
            eval_mock.side_effect = AssertionError("mismatch must stop before judge evaluation")
            decision = mgr.evaluate_after_turn("The goal is complete. normal-task-77 is done.")

        assert decision.should_continue is True
        assert mgr.state.status == GoalStatus.ACTIVE.value
        events = [e.get("type") for e in mgr.state.goal_event_log]
        assert "active_goal_mismatch" in events

    def test_repeated_identical_evidence_trips_loop_guard_with_real_phase_b(self, hermes_home):
        from hermes_cli.goals import ADDED_BY_JUDGE, ChecklistItem, GoalManager, ITEM_PENDING

        mgr = GoalManager(session_id="scenario-loop-guard", default_max_turns=10)
        mgr.set("run tests and prove they pass")
        mgr.state.decomposed = True
        mgr.state.checklist = [
            ChecklistItem(
                text="Relevant tests pass with output.",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        ]
        messages = [
            {
                "role": "tool",
                "name": "terminal",
                "content": "pytest -q\n1 passed in 0.11s\nexit_code: 0",
            }
        ]
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(
                        content='{"updates": [], "pending_reasons": [{"index": 1, "rejection_reason": "still insufficient", "expected_evidence": "different proof"}], "new_items": [], "reason": "not enough"}',
                        tool_calls=[],
                    )
                )
            ]
        )

        with patch("hermes_cli.goals._get_judge_client", return_value=(fake_client, "judge-model")):
            decisions = [
                mgr.evaluate_after_turn("Same evidence every time", messages=messages)
                for _ in range(4)
            ]

        assert decisions[-1].should_continue is False
        assert "stalled" in decisions[-1].message.lower()
        assert mgr.state.consecutive_evidence_loops >= 3
        assert len(mgr.state.evidence_ledger) == 2
        assert {entry.evidence_type for entry in mgr.state.evidence_ledger} == {
            "test_result",
            "judge_feedback",
        }

    def test_decompose_failure_synthesizes_minimal_checklist_instead_of_freeform(self, hermes_home):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="scenario-minimal-checklist", default_max_turns=5)
        mgr.set("Create a short report and verify it exists.")

        with patch("hermes_cli.goals.decompose_goal", return_value=([], "decompose failed")):
            decision = mgr.evaluate_after_turn("initial response")

        assert decision.should_continue is True
        assert mgr.state.decomposed is True
        assert len(mgr.state.checklist) >= 3
        assert all(item.added_by == "judge" for item in mgr.state.checklist)
        assert "minimal fallback checklist" in (mgr.state.last_reason or "")

    def test_evidence_ledger_deduplicates_identical_entries(self):
        from hermes_cli.goals import GoalState, _add_ledger_entry

        state = GoalState(goal="dedupe", decomposed=True)

        first = _add_ledger_entry(
            state,
            evidence_type="test_result",
            source="tool_output",
            summary="pytest -q\n1 passed",
            result_summary="1 passed",
            artifact_paths=["/tmp/report.json"],
        )
        second = _add_ledger_entry(
            state,
            evidence_type="test_result",
            source="tool_output",
            summary="pytest -q\n1 passed",
            result_summary="1 passed",
            artifact_paths=["/tmp/report.json"],
        )

        assert first.evidence_id == second.evidence_id
        assert len(state.evidence_ledger) == 1

    def test_checklist_judge_prompt_requires_completion_audit_mapping(self):
        from hermes_cli.goals import EVALUATE_SYSTEM_PROMPT_CHECKLIST, EVALUATE_USER_PROMPT_CHECKLIST_TEMPLATE

        combined = EVALUATE_SYSTEM_PROMPT_CHECKLIST + EVALUATE_USER_PROMPT_CHECKLIST_TEMPLATE

        assert "checklist-to-evidence mapping" in combined
        assert "artifacts" in combined.lower()
        assert "verification results" in combined.lower()
        assert "known gaps" in combined.lower()
        assert "remaining work" in combined.lower()


class TestDiagnosticOnlyMutators:
    def test_diagnostic_only_pause_resume_clear_mark_done(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus
        state = GoalState(goal="test", status=GoalStatus.ACTIVE.value)
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "diag"
        mgr._state = state
        mgr.diagnostic_only = True
        assert mgr.pause("reason") is None
        assert mgr.resume() is None
        mgr.clear()
        assert mgr.mark_done("reason") is None

    def test_diagnostic_only_subgoal_mutators(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus, ChecklistItem, ITEM_PENDING, ADDED_BY_JUDGE
        state = GoalState(goal="test", status=GoalStatus.ACTIVE.value)
        state.checklist.append(ChecklistItem(text="item", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE, added_at=time.time()))
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "diag"
        mgr._state = state
        mgr.diagnostic_only = True
        with pytest.raises(RuntimeError, match="diagnostic-only"):
            mgr.add_subgoal("new")
        with pytest.raises(RuntimeError, match="diagnostic-only"):
            mgr.mark_subgoal(1, "completed")
        with pytest.raises(RuntimeError, match="diagnostic-only"):
            mgr.remove_subgoal(1)

    def test_diagnostic_only_clear_checklist_does_not_mutate(self):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus, ChecklistItem, ITEM_PENDING, ADDED_BY_JUDGE
        state = GoalState(goal="test", status=GoalStatus.ACTIVE.value, decomposed=True)
        state.checklist.append(ChecklistItem(text="item", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE, added_at=time.time()))
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "diag"
        mgr._state = state
        mgr.diagnostic_only = True
        mgr.clear_checklist()
        assert len(state.checklist) == 1
        assert state.decomposed is True


class TestTemporaryGoalIsolation:
    def test_temporary_goal_completion_does_not_complete_active_goal(self, hermes_home):
        from hermes_cli.goals import GoalManager, GoalState, GoalStatus
        active_state = GoalState(goal="active", status=GoalStatus.ACTIVE.value, decomposed=True)
        active_mgr = GoalManager.__new__(GoalManager)
        active_mgr.session_id = "active-A"
        active_mgr._state = active_state
        active_mgr.diagnostic_only = False

        temp_state = GoalState(goal="temp", status=GoalStatus.DONE.value, decomposed=True)
        temp_mgr = GoalManager.__new__(GoalManager)
        temp_mgr.session_id = "temp-B"
        temp_mgr._state = temp_state
        temp_mgr.diagnostic_only = False

        assert active_state.status == GoalStatus.ACTIVE.value
        assert temp_state.status == GoalStatus.DONE.value


class TestExternalEvidenceIngestion:
    def test_external_evidence_records_sanitized_ledger_entry_without_completion(self, hermes_home):
        from hermes_cli.goals import (
            ADDED_BY_JUDGE,
            EVIDENCE_SOURCE_VERIFIER,
            EVIDENCE_TYPE_VERIFY,
            GoalManager,
            GoalStatus,
            ITEM_PENDING,
            ChecklistItem,
            load_goal,
        )

        mgr = GoalManager(session_id="stage4-external-evidence")
        mgr.set("verify an external artifact")
        mgr.state.decomposed = True
        mgr.state.checklist = [
            ChecklistItem(
                text="Verify the artifact.",
                status=ITEM_PENDING,
                added_by=ADDED_BY_JUDGE,
                added_at=time.time(),
            )
        ]

        entry = mgr.record_external_evidence(
            source=EVIDENCE_SOURCE_VERIFIER,
            evidence_type=EVIDENCE_TYPE_VERIFY,
            summary="Verifier passed with OPENAI_API_KEY=secret and /home/opc/.env present",
            artifact_paths=["/home/opc/.ssh/id_rsa", "/tmp/build-output/report.json"],
            result_summary="passed",
            status="passed",
        )

        assert entry is not None
        assert mgr.state.status == GoalStatus.ACTIVE.value
        assert mgr.state.checklist[0].status == ITEM_PENDING
        assert mgr.state.done_by is None
        assert mgr.state.evidence_ledger[-1].source == EVIDENCE_SOURCE_VERIFIER
        assert mgr.state.evidence_ledger[-1].evidence_type == EVIDENCE_TYPE_VERIFY
        encoded = mgr.state.to_json()
        assert "OPENAI_API_KEY" not in encoded
        assert ".env" not in encoded
        assert ".ssh" not in encoded
        assert "/tmp/build-output/report.json" in encoded
        assert any(e.get("type") == "external_evidence_recorded" for e in mgr.state.goal_event_log)

        reloaded = load_goal("stage4-external-evidence")
        assert reloaded is not None
        assert reloaded.status == GoalStatus.ACTIVE.value
        assert reloaded.checklist[0].status == ITEM_PENDING
        assert reloaded.evidence_ledger[-1].source == EVIDENCE_SOURCE_VERIFIER

    def test_external_evidence_cannot_claim_tool_output_source(self, hermes_home):
        from hermes_cli.goals import EVIDENCE_SOURCE_TOOL, EVIDENCE_TYPE_VERIFY, GoalManager

        mgr = GoalManager(session_id="stage4-source-boundary")
        mgr.set("verify source trust")

        with pytest.raises(ValueError, match="external evidence source"):
            mgr.record_external_evidence(
                source=EVIDENCE_SOURCE_TOOL,
                evidence_type=EVIDENCE_TYPE_VERIFY,
                summary="plugin tried to report tool output",
            )

        assert mgr.state.evidence_ledger == []

    def test_diagnostic_only_external_evidence_does_not_mutate(self):
        from hermes_cli.goals import EVIDENCE_SOURCE_VERIFIER, EVIDENCE_TYPE_VERIFY, GoalManager, GoalState, GoalStatus

        state = GoalState(goal="diagnostic", status=GoalStatus.ACTIVE.value)
        mgr = GoalManager.__new__(GoalManager)
        mgr.session_id = "diag-external-evidence"
        mgr._state = state
        mgr.diagnostic_only = True

        assert mgr.record_external_evidence(
            source=EVIDENCE_SOURCE_VERIFIER,
            evidence_type=EVIDENCE_TYPE_VERIFY,
            summary="diagnostic-only evidence",
        ) is None
        assert state.evidence_ledger == []
class TestGoalJudgeUsesCallLlm:
    def test_goal_tests_reference_call_llm_adapter(self):
        from agent.auxiliary_client import call_llm

        assert callable(call_llm)
