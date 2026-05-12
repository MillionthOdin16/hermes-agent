"""Tests for hermes_cli/goals.py — persistent cross-turn goals."""

from __future__ import annotations

import json
from unittest.mock import patch, MagicMock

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
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(None, None),
        ):
            verdict, _, _ = goals.judge_goal("my goal", "my response")
        assert verdict == "continue"

    def test_api_error_continues(self):
        """Judge exception → fail-open continue (don't wedge progress on judge bugs)."""
        from hermes_cli import goals

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = RuntimeError("boom")
        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            verdict, reason, _ = goals.judge_goal("goal", "response")
        assert verdict == "continue"
        assert "judge error" in reason.lower()

    def test_judge_says_done(self):
        from hermes_cli import goals

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content='{"done": true, "reason": "achieved"}')
                )
            ]
        )
        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            verdict, reason, _ = goals.judge_goal("goal", "agent response")
        assert verdict == "done"
        assert reason == "achieved"

    def test_judge_says_continue(self):
        from hermes_cli import goals

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[
                MagicMock(
                    message=MagicMock(content='{"done": false, "reason": "not yet"}')
                )
            ]
        )
        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            verdict, reason, _ = goals.judge_goal("goal", "agent response")
        assert verdict == "continue"
        assert reason == "not yet"


# ──────────────────────────────────────────────────────────────────────
# GoalManager lifecycle + persistence
# ──────────────────────────────────────────────────────────────────────


class TestGoalManager:
    def test_no_goal_initial(self, hermes_home):
        from hermes_cli.goals import GoalManager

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
        assert state.max_turns == 5
        assert state.turns_used == 0
        assert mgr.is_active()
        assert "active" in mgr.status_line().lower()
        assert "port the thing" in mgr.status_line()

    def test_set_rejects_empty(self, hermes_home):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="test-sid-3")
        with pytest.raises(ValueError):
            mgr.set("")
        with pytest.raises(ValueError):
            mgr.set("   ")

    def test_pause_and_resume(self, hermes_home):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="test-sid-4")
        mgr.set("goal text")
        mgr.pause(reason="user-paused")
        assert mgr.state.status == "paused"
        assert not mgr.is_active()
        assert mgr.has_goal()

        mgr.resume()
        assert mgr.state.status == "active"
        assert mgr.is_active()

    def test_goal_decision_is_typed_and_dict_compatible(self):
        from hermes_cli.goals import GoalDecision, GoalStatus, GoalVerdict

        decision = GoalDecision(
            status=GoalStatus.ACTIVE,
            should_continue=True,
            continuation_prompt="keep going",
            verdict=GoalVerdict.CONTINUE,
            reason="more work",
            message="visible status",
        )

        assert decision.status is GoalStatus.ACTIVE
        assert decision.verdict is GoalVerdict.CONTINUE
        assert decision["status"] == "active"
        assert decision["verdict"] == "continue"
        assert decision.get("should_continue") is True
        assert decision.get("missing", "fallback") == "fallback"
        assert "status" in decision
        assert list(decision.keys()) == [
            "status",
            "should_continue",
            "continuation_prompt",
            "verdict",
            "reason",
            "message",
        ]
        assert dict(decision.items())["message"] == "visible status"
        assert len(decision) == 6
        assert decision.to_dict() == {
            "status": "active",
            "should_continue": True,
            "continuation_prompt": "keep going",
            "verdict": "continue",
            "reason": "more work",
            "message": "visible status",
        }

    def test_evaluate_after_turn_returns_goal_decision(self, hermes_home):
        from hermes_cli.goals import GoalDecision, GoalManager, GoalVerdict

        mgr = GoalManager(session_id="decision-sid")
        decision = mgr.evaluate_after_turn("anything")

        assert isinstance(decision, GoalDecision)
        assert decision.verdict is GoalVerdict.INACTIVE
        assert decision["verdict"] == "inactive"

    def test_clear(self, hermes_home):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="test-sid-5")
        mgr.set("goal")
        mgr.clear()
        assert mgr.state is None
        assert not mgr.is_active()

    def test_persistence_across_managers(self, hermes_home):
        """Key invariant: a second manager on the same session sees the goal.

        This is what makes /resume work — each session rebinds its
        GoalManager and picks up the saved state.
        """
        from hermes_cli.goals import GoalManager

        mgr1 = GoalManager(session_id="persist-sid")
        mgr1.set("do the thing")

        mgr2 = GoalManager(session_id="persist-sid")
        assert mgr2.state is not None
        assert mgr2.state.goal == "do the thing"
        assert mgr2.is_active()

    def test_evaluate_after_turn_done(self, hermes_home):
        """Judge says done → status=done, no continuation.

        Skips Phase-A decompose by patching ``decompose_goal`` to return
        an empty checklist so the manager falls through to the freeform
        judge path (legacy behavior preserved when decompose is unavailable).
        """
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="eval-sid-1")
        mgr.set("ship it")

        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(goals, "judge_goal_freeform", return_value=("done", "shipped", False)):
            decision = mgr.evaluate_after_turn("I shipped the feature.")

        assert decision["verdict"] == "done"
        assert decision["should_continue"] is False
        assert decision["continuation_prompt"] is None
        assert mgr.state.status == "done"
        assert mgr.state.turns_used == 1

    def test_evaluate_after_turn_continue_under_budget(self, hermes_home):
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="eval-sid-2", default_max_turns=5)
        mgr.set("a long goal")

        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(goals, "judge_goal_freeform", return_value=("continue", "more work", False)):
            decision = mgr.evaluate_after_turn("made some progress")

        assert decision["verdict"] == "continue"
        assert decision["should_continue"] is True
        assert decision["continuation_prompt"] is not None
        assert "a long goal" in decision["continuation_prompt"]
        assert mgr.state.status == "active"
        assert mgr.state.turns_used == 1

    def test_evaluate_after_turn_budget_exhausted(self, hermes_home):
        """When turn budget hits ceiling, auto-pause instead of continuing.

        With ``>`` semantics, max_turns=N means the goal gets exactly N
        productive turns (turns_used 0..N-1) and pauses when turns_used
        exceeds N.
        """
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="eval-sid-3", default_max_turns=2)
        mgr.set("hard goal")

        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(goals, "judge_goal_freeform", return_value=("continue", "not yet", False)):
            d1 = mgr.evaluate_after_turn("step 1")
            assert d1["should_continue"] is True
            assert mgr.state.turns_used == 1
            assert mgr.state.status == "active"

            d2 = mgr.evaluate_after_turn("step 2")
            # turns_used=2, max_turns=2 → 2 > 2 is False → still active
            assert d2["should_continue"] is True
            assert mgr.state.turns_used == 2
            assert mgr.state.status == "active"

            d3 = mgr.evaluate_after_turn("step 3")
            # turns_used=3 > max_turns=2 → paused
            assert d3["should_continue"] is False
            assert mgr.state.status == "paused"
            assert mgr.state.turns_used == 3
            assert "budget" in (mgr.state.paused_reason or "").lower()

    def test_evaluate_after_turn_inactive(self, hermes_home):
        """evaluate_after_turn is a no-op when goal isn't active."""
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="eval-sid-4")
        d = mgr.evaluate_after_turn("anything")
        assert d["verdict"] == "inactive"
        assert d["should_continue"] is False

        mgr.set("a goal")
        mgr.pause()
        d2 = mgr.evaluate_after_turn("anything")
        assert d2["verdict"] == "inactive"
        assert d2["should_continue"] is False

    def test_continuation_prompt_shape(self, hermes_home):
        """The continuation prompt must include the goal text verbatim —
        and must be safe to inject as a user-role message (prompt-cache
        invariants: no system-prompt mutation)."""
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="cont-sid")
        mgr.set("port goal command to hermes")
        prompt = mgr.next_continuation_prompt()
        assert prompt is not None
        assert "port goal command to hermes" in prompt
        assert prompt.strip()  # non-empty


# ──────────────────────────────────────────────────────────────────────
# Smoke: CommandDef is wired
# ──────────────────────────────────────────────────────────────────────


def test_goal_command_in_registry():
    from hermes_cli.commands import resolve_command

    cmd = resolve_command("goal")
    assert cmd is not None
    assert cmd.name == "goal"


def test_goal_command_dispatches_in_cli_registry_helpers():
    """goal shows up in autocomplete / help categories alongside other Session cmds."""
    from hermes_cli.commands import COMMANDS, COMMANDS_BY_CATEGORY

    assert "/goal" in COMMANDS
    session_cmds = COMMANDS_BY_CATEGORY.get("Session", {})
    assert "/goal" in session_cmds


# ──────────────────────────────────────────────────────────────────────
# Auto-pause on consecutive judge parse failures
# ──────────────────────────────────────────────────────────────────────


class TestJudgeParseFailureAutoPause:
    """Regression: weak judge models (e.g. deepseek-v4-flash) that return
    empty strings or non-JSON prose must auto-pause the loop after N turns
    instead of burning the whole turn budget."""

    def test_parse_response_flags_empty_as_parse_failure(self):
        from hermes_cli.goals import _parse_judge_response

        done, reason, parse_failed = _parse_judge_response("")
        assert done is False
        assert parse_failed is True
        assert "empty" in reason.lower()

    def test_parse_response_flags_non_json_as_parse_failure(self):
        from hermes_cli.goals import _parse_judge_response

        done, reason, parse_failed = _parse_judge_response(
            "Let me analyze whether the goal is fully satisfied based on the agent's response..."
        )
        assert done is False
        assert parse_failed is True
        assert "not json" in reason.lower()

    def test_parse_response_clean_json_is_not_parse_failure(self):
        from hermes_cli.goals import _parse_judge_response

        done, _, parse_failed = _parse_judge_response(
            '{"done": false, "reason": "more work"}'
        )
        assert done is False
        assert parse_failed is False

    def test_api_error_does_not_count_as_parse_failure(self):
        """Transient network/API errors must not trip the auto-pause guard."""
        from hermes_cli import goals

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = RuntimeError("connection reset")
        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
        ):
            verdict, _, parse_failed = goals.judge_goal("goal", "response")
        assert verdict == "continue"
        assert parse_failed is False

    def test_empty_judge_reply_flagged_as_parse_failure(self):
        """End-to-end: judge returns empty content → parse_failed=True."""
        from hermes_cli import goals

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content=""))]
        )
        with patch(
            "agent.auxiliary_client.get_text_auxiliary_client",
            return_value=(fake_client, "judge-model"),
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

        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(
                 goals, "judge_goal_freeform",
                 return_value=("continue", "judge returned empty response", True),
             ):
            d1 = mgr.evaluate_after_turn("step 1")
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

        # Two parse failures…
        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(
                 goals, "judge_goal_freeform",
                 return_value=("continue", "not json", True),
             ):
            mgr.evaluate_after_turn("step 1")
            mgr.evaluate_after_turn("step 2")
            assert mgr.state.consecutive_parse_failures == 2

        # …then one clean reply resets the counter.
        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(
                 goals, "judge_goal_freeform",
                 return_value=("continue", "making progress", False),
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

        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(
                 goals, "judge_goal_freeform",
                 return_value=("continue", "judge error: RuntimeError", False),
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

        with patch.object(goals, "decompose_goal", return_value=([], "stub")), \
             patch.object(
                 goals, "judge_goal_freeform",
                 return_value=("continue", "empty", True),
             ):
            mgr.evaluate_after_turn("r")
            mgr.evaluate_after_turn("r")

        reloaded = load_goal("parse-fail-sid-4")
        assert reloaded is not None
        assert reloaded.consecutive_parse_failures == 2


# ──────────────────────────────────────────────────────────────────────
# Checklist mode: GoalState backcompat + ChecklistItem
# ──────────────────────────────────────────────────────────────────────


class TestGoalStateBackcompat:
    def test_old_state_meta_row_loads_without_checklist_fields(self):
        """A goal serialized BEFORE the checklist fields existed must
        round-trip through GoalState.from_json with empty defaults."""
        from hermes_cli.goals import GoalState

        legacy_json = json.dumps({
            "goal": "do the thing",
            "status": "active",
            "turns_used": 3,
            "max_turns": 20,
            "created_at": 1.0,
            "last_turn_at": 2.0,
            "last_verdict": "continue",
            "last_reason": "still working",
            "paused_reason": None,
            "consecutive_parse_failures": 1,
        })
        state = GoalState.from_json(legacy_json)
        assert state.goal == "do the thing"
        assert state.checklist == []
        assert state.decomposed is False

    def test_new_state_round_trip(self):
        from hermes_cli.goals import (
            ChecklistItem,
            GoalState,
            ITEM_COMPLETED,
            ITEM_PENDING,
            ADDED_BY_JUDGE,
            ADDED_BY_USER,
        )

        state = GoalState(
            goal="g",
            decomposed=True,
            checklist=[
                ChecklistItem(text="a", status=ITEM_COMPLETED,
                              added_by=ADDED_BY_JUDGE, evidence="done"),
                ChecklistItem(text="b", status=ITEM_PENDING,
                              added_by=ADDED_BY_USER),
            ],
        )
        round_tripped = GoalState.from_json(state.to_json())
        assert round_tripped.decomposed is True
        assert len(round_tripped.checklist) == 2
        assert round_tripped.checklist[0].text == "a"
        assert round_tripped.checklist[0].status == ITEM_COMPLETED
        assert round_tripped.checklist[0].evidence == "done"
        assert round_tripped.checklist[1].added_by == ADDED_BY_USER

    def test_checklist_counts_and_all_terminal(self):
        from hermes_cli.goals import (
            ChecklistItem, GoalState,
            ITEM_COMPLETED, ITEM_IMPOSSIBLE, ITEM_PENDING,
        )

        state = GoalState(
            goal="g",
            checklist=[
                ChecklistItem(text="a", status=ITEM_COMPLETED),
                ChecklistItem(text="b", status=ITEM_IMPOSSIBLE),
                ChecklistItem(text="c", status=ITEM_PENDING),
            ],
        )
        total, done, imp, pending = state.checklist_counts()
        assert (total, done, imp, pending) == (3, 1, 1, 1)
        assert state.all_terminal() is False

        state.checklist[2].status = ITEM_IMPOSSIBLE
        assert state.all_terminal() is True

    def test_empty_checklist_is_not_all_terminal(self):
        """Empty list must NOT be considered done."""
        from hermes_cli.goals import GoalState

        state = GoalState(goal="g")
        assert state.all_terminal() is False


# ──────────────────────────────────────────────────────────────────────
# Phase A: decompose
# ──────────────────────────────────────────────────────────────────────


class TestPhaseADecompose:
    def test_decompose_writes_checklist_and_marks_decomposed(self, hermes_home):
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, ITEM_PENDING, ADDED_BY_JUDGE

        mgr = GoalManager(session_id="phase-a-sid-1")
        mgr.set("build a website")

        items = [{"text": "homepage exists"}, {"text": "is mobile-friendly"}]
        with patch.object(goals, "decompose_goal", return_value=(items, None)):
            d = mgr.evaluate_after_turn("(initial response)")

        assert d["verdict"] == "decompose"
        assert d["should_continue"] is True
        # Phase A produces a continuation prompt that includes the checklist.
        assert d["continuation_prompt"] is not None
        assert "Checklist progress" in d["continuation_prompt"]
        assert mgr.state.decomposed is True
        assert len(mgr.state.checklist) == 2
        assert mgr.state.checklist[0].text == "homepage exists"
        assert mgr.state.checklist[0].status == ITEM_PENDING
        assert mgr.state.checklist[0].added_by == ADDED_BY_JUDGE

    def test_decompose_only_runs_once(self, hermes_home):
        """Decomposed=True after first call. Subsequent calls go to Phase B."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="phase-a-sid-2")
        mgr.set("g")

        with patch.object(
            goals, "decompose_goal", return_value=([{"text": "x"}], None)
        ) as decompose_mock, patch.object(
            goals, "evaluate_checklist",
            return_value=({"updates": [], "new_items": [], "reason": "..."}, False),
        ) as eval_mock:
            mgr.evaluate_after_turn("turn 1")
            mgr.evaluate_after_turn("turn 2")
            mgr.evaluate_after_turn("turn 3")

        assert decompose_mock.call_count == 1
        assert eval_mock.call_count == 2

    def test_decompose_failure_falls_back_to_freeform(self, hermes_home):
        """If decompose returns no items, manager falls through to freeform judge."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="phase-a-sid-3")
        mgr.set("g")

        with patch.object(goals, "decompose_goal", return_value=([], "model error")), \
             patch.object(goals, "judge_goal_freeform",
                          return_value=("done", "shipped", False)):
            d = mgr.evaluate_after_turn("done!")

        assert d["verdict"] == "done"
        assert mgr.state.decomposed is True
        assert mgr.state.checklist == []


# ──────────────────────────────────────────────────────────────────────
# Phase B: evaluate (checklist mode)
# ──────────────────────────────────────────────────────────────────────


class TestPhaseBChecklist:
    def _make_decomposed_mgr(self, sid: str, items):
        """Helper: skip Phase A, install a decomposed checklist directly."""
        from hermes_cli.goals import (
            GoalManager, ChecklistItem, ITEM_PENDING, ADDED_BY_JUDGE,
        )
        from hermes_cli import goals as _g
        mgr = GoalManager(session_id=sid)
        mgr.set("a goal")
        mgr.state.decomposed = True
        mgr.state.checklist = [
            ChecklistItem(text=t, status=ITEM_PENDING, added_by=ADDED_BY_JUDGE)
            for t in items
        ]
        _g.save_goal(sid, mgr.state)
        return mgr

    def test_judge_flips_pending_to_completed(self, hermes_home):
        from hermes_cli import goals
        from hermes_cli.goals import ITEM_COMPLETED, ITEM_PENDING

        mgr = self._make_decomposed_mgr("phase-b-1", ["a", "b", "c"])
        with patch.object(
            goals, "evaluate_checklist",
            return_value=(
                {
                    "updates": [
                        {"index": 0, "status": "completed", "evidence": "done"},
                        {"index": 1, "status": "completed", "evidence": "shipped"},
                    ],
                    "new_items": [],
                    "reason": "made progress",
                },
                False,
            ),
        ):
            d = mgr.evaluate_after_turn("agent did stuff")

        assert d["verdict"] == "continue"
        assert mgr.state.checklist[0].status == ITEM_COMPLETED
        assert mgr.state.checklist[0].evidence == "done"
        assert mgr.state.checklist[1].status == ITEM_COMPLETED
        assert mgr.state.checklist[2].status == ITEM_PENDING

    def test_goal_done_when_all_items_terminal(self, hermes_home):
        from hermes_cli import goals

        mgr = self._make_decomposed_mgr("phase-b-2", ["a", "b"])
        with patch.object(
            goals, "evaluate_checklist",
            return_value=(
                {
                    "updates": [
                        {"index": 0, "status": "completed", "evidence": "ok"},
                        {"index": 1, "status": "impossible", "evidence": "blocked"},
                    ],
                    "new_items": [],
                    "reason": "all done or blocked",
                },
                False,
            ),
        ):
            d = mgr.evaluate_after_turn("response")

        assert d["verdict"] == "done"
        assert d["should_continue"] is False
        assert mgr.state.status == "done"

    def test_stickiness_judge_cannot_regress_completed(self, hermes_home):
        """Once an item is completed, judge updates trying to flip it back are ignored."""
        from hermes_cli import goals
        from hermes_cli.goals import ITEM_COMPLETED

        mgr = self._make_decomposed_mgr("phase-b-stick", ["a"])
        # First turn completes item 0.
        with patch.object(
            goals, "evaluate_checklist",
            return_value=(
                {
                    "updates": [{"index": 0, "status": "completed", "evidence": "yes"}],
                    "new_items": [],
                    "reason": "done",
                },
                False,
            ),
        ):
            mgr.evaluate_after_turn("turn 1")
        assert mgr.state.checklist[0].status == ITEM_COMPLETED
        # Second turn: judge tries to send a non-terminal update.
        # _parse_evaluate_response already filters non-terminal, but at the
        # apply layer we also skip terminal items entirely. Smoke both.
        with patch.object(
            goals, "evaluate_checklist",
            return_value=(
                {
                    "updates": [{"index": 0, "status": "impossible", "evidence": "regress"}],
                    "new_items": [],
                    "reason": "trying to regress",
                },
                False,
            ),
        ):
            mgr.evaluate_after_turn("turn 2")
        # Sticky: status stays completed, evidence unchanged.
        assert mgr.state.checklist[0].status == ITEM_COMPLETED
        assert mgr.state.checklist[0].evidence == "yes"

    def test_judge_appends_new_items(self, hermes_home):
        from hermes_cli import goals

        mgr = self._make_decomposed_mgr("phase-b-new", ["a"])
        with patch.object(
            goals, "evaluate_checklist",
            return_value=(
                {
                    "updates": [],
                    "new_items": [{"text": "newly discovered"}, {"text": "also this"}],
                    "reason": "found more work",
                },
                False,
            ),
        ):
            mgr.evaluate_after_turn("response")
        assert len(mgr.state.checklist) == 3
        assert mgr.state.checklist[1].text == "newly discovered"
        assert mgr.state.checklist[1].added_by == "judge"


# ──────────────────────────────────────────────────────────────────────
# /subgoal user controls
# ──────────────────────────────────────────────────────────────────────


class TestSubgoalUserControls:
    def test_add_subgoal_appends_user_item(self, hermes_home):
        from hermes_cli.goals import GoalManager, ITEM_PENDING, ADDED_BY_USER

        mgr = GoalManager(session_id="user-sid-1")
        mgr.set("g")
        item = mgr.add_subgoal("user added")
        assert item.text == "user added"
        assert item.status == ITEM_PENDING
        assert item.added_by == ADDED_BY_USER
        assert len(mgr.state.checklist) == 1

    def test_add_subgoal_requires_active_goal(self, hermes_home):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager(session_id="user-sid-2")
        with pytest.raises(RuntimeError):
            mgr.add_subgoal("x")

    def test_add_subgoal_rejects_empty_text(self, hermes_home):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager(session_id="user-sid-3")
        mgr.set("g")
        with pytest.raises(ValueError):
            mgr.add_subgoal("   ")

    def test_mark_subgoal_uses_1_based_index(self, hermes_home):
        from hermes_cli.goals import GoalManager, ITEM_COMPLETED, ITEM_IMPOSSIBLE
        mgr = GoalManager(session_id="user-sid-4")
        mgr.set("g")
        mgr.add_subgoal("a")
        mgr.add_subgoal("b")
        mgr.add_subgoal("c")
        mgr.mark_subgoal(2, "completed")
        mgr.mark_subgoal(3, "impossible")
        assert mgr.state.checklist[0].status == "pending"
        assert mgr.state.checklist[1].status == ITEM_COMPLETED
        assert mgr.state.checklist[2].status == ITEM_IMPOSSIBLE

    def test_mark_subgoal_rejects_invalid_index(self, hermes_home):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager(session_id="user-sid-5")
        mgr.set("g")
        mgr.add_subgoal("a")
        with pytest.raises(IndexError):
            mgr.mark_subgoal(5, "completed")
        with pytest.raises(IndexError):
            mgr.mark_subgoal(0, "completed")

    def test_user_can_revert_terminal_item(self, hermes_home):
        """User mark_subgoal bypasses stickiness — only path to revert."""
        from hermes_cli.goals import GoalManager, ITEM_COMPLETED, ITEM_PENDING
        mgr = GoalManager(session_id="user-sid-6")
        mgr.set("g")
        mgr.add_subgoal("a")
        mgr.mark_subgoal(1, "completed")
        assert mgr.state.checklist[0].status == ITEM_COMPLETED
        mgr.mark_subgoal(1, "pending")
        assert mgr.state.checklist[0].status == ITEM_PENDING

    def test_remove_subgoal(self, hermes_home):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager(session_id="user-sid-7")
        mgr.set("g")
        mgr.add_subgoal("a")
        mgr.add_subgoal("b")
        mgr.add_subgoal("c")
        removed = mgr.remove_subgoal(2)
        assert removed.text == "b"
        assert [it.text for it in mgr.state.checklist] == ["a", "c"]

    def test_clear_checklist_resets_decomposed(self, hermes_home):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager(session_id="user-sid-8")
        mgr.set("g")
        mgr.state.decomposed = True
        mgr.add_subgoal("a")
        mgr.clear_checklist()
        assert mgr.state.checklist == []
        assert mgr.state.decomposed is False


# ──────────────────────────────────────────────────────────────────────
# Conversation dump
# ──────────────────────────────────────────────────────────────────────


class TestConversationDump:
    def test_dump_writes_messages_to_goals_dir(self, hermes_home):
        from hermes_cli.goals import dump_conversation, conversation_dump_path

        msgs = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
        path = dump_conversation("dump-sid-1", msgs)
        assert path is not None
        assert path.exists()
        # Path is under <HERMES_HOME>/goals/<sid>.json
        assert path.parent.name == "goals"
        assert path.name == "dump-sid-1.json"

        loaded = json.loads(path.read_text())
        assert loaded == msgs

        # conversation_dump_path returns the same path
        assert conversation_dump_path("dump-sid-1") == path

    def test_dump_handles_unsafe_session_id(self, hermes_home):
        from hermes_cli.goals import dump_conversation

        path = dump_conversation("evil/../../sid", [{"role": "user", "content": "x"}])
        assert path is not None
        # No traversal — slashes are normalized to underscores. (Periods are
        # preserved because they're legitimate in filenames; the resulting
        # name still cannot escape <HERMES_HOME>/goals/ since path
        # separators are gone.)
        assert "/" not in path.name
        assert path.parent.name == "goals"
        # Verify the resolved path stays under the goals dir.
        from hermes_cli.goals import _goals_dump_dir
        goals_dir = _goals_dump_dir().resolve()
        assert str(path.resolve()).startswith(str(goals_dir))

    def test_dump_skips_when_messages_empty(self, hermes_home):
        from hermes_cli.goals import dump_conversation
        assert dump_conversation("sid", []) is None
        assert dump_conversation("", [{"role": "user", "content": "x"}]) is None


# ──────────────────────────────────────────────────────────────────────
# Judge read_file tool: path restriction
# ──────────────────────────────────────────────────────────────────────


class TestJudgeReadFile:
    def test_restricted_to_allowed_path(self, hermes_home, tmp_path):
        from hermes_cli.goals import _judge_read_file

        allowed = tmp_path / "allowed.json"
        allowed.write_text("hello\nworld\n")

        ok = _judge_read_file(str(allowed), allowed_path=allowed)
        loaded = json.loads(ok)
        assert loaded["content"].startswith("hello")

        # Try to read a different file.
        sneaky = tmp_path / "secret.txt"
        sneaky.write_text("nope\n")
        denied = _judge_read_file(str(sneaky), allowed_path=allowed)
        loaded = json.loads(denied)
        assert "error" in loaded
        assert "restricted" in loaded["error"]

    def test_pagination(self, hermes_home, tmp_path):
        from hermes_cli.goals import _judge_read_file
        f = tmp_path / "big.json"
        f.write_text("\n".join(f"line-{i}" for i in range(50)) + "\n")

        # offset=10, limit=5 should return lines 10..14.
        result = json.loads(_judge_read_file(str(f), offset=10, limit=5, allowed_path=f))
        assert result["returned"] == 5
        assert "line-9" in result["content"]   # 1-based: line 10 == zero-indexed 9
        assert result["next_offset"] == 15


# ──────────────────────────────────────────────────────────────────────
# Index conversion: judge emits 1-based, apply layer uses 0-based
# ──────────────────────────────────────────────────────────────────────


class TestJudgeIndexConversion:
    def test_parse_evaluate_converts_1based_to_0based(self):
        """The judge sees the checklist with 1-based indices (rendered as
        '1. [ ] foo, 2. [ ] bar'). It emits updates with those same indices.
        ``_parse_evaluate_response`` must convert them to 0-based so the
        apply layer can index ``state.checklist`` directly.
        """
        from hermes_cli.goals import _parse_evaluate_response

        raw = '''
        {"updates": [
            {"index": 1, "status": "completed", "evidence": "first item"},
            {"index": 3, "status": "impossible", "evidence": "third item"}
        ],
         "new_items": [],
         "reason": "evaluated"}
        '''
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parse_failed is False
        # 1 → 0, 3 → 2
        assert [u["index"] for u in parsed["updates"]] == [0, 2]
        assert parsed["updates"][0]["evidence"] == "first item"
        assert parsed["updates"][1]["status"] == "impossible"

    def test_full_round_trip_judge_index_to_state(self, hermes_home):
        """End-to-end: judge emits 1-based, parser converts, apply layer
        flips the right items in state.checklist."""
        from hermes_cli import goals
        from hermes_cli.goals import (
            GoalManager, ChecklistItem, ITEM_PENDING, ITEM_COMPLETED,
            ADDED_BY_JUDGE,
        )

        mgr = GoalManager(session_id="idx-round-trip")
        mgr.set("g")
        mgr.state.decomposed = True
        mgr.state.checklist = [
            ChecklistItem(text="first", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE),
            ChecklistItem(text="second", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE),
            ChecklistItem(text="third", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE),
        ]
        goals.save_goal("idx-round-trip", mgr.state)

        # Simulate the judge returning a raw-JSON Phase-B reply via the
        # auxiliary client: the parser handles the 1-based → 0-based
        # conversion so the apply layer flips item 1 (text="first").
        class FakeMessage:
            content = '''
            {"updates": [{"index": 1, "status": "completed", "evidence": "first done"}],
             "new_items": [],
             "reason": "..."}
            '''
            tool_calls = None

        class FakeChoice:
            message = FakeMessage()

        class FakeResponse:
            choices = [FakeChoice()]

        class FakeClient:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        return FakeResponse()

        with patch.object(goals, "_get_judge_client", return_value=(FakeClient, "fake-model")):
            mgr.evaluate_after_turn("ran the script and item 1 is done")

        # Item 1 (text="first") should now be completed.
        assert mgr.state.checklist[0].text == "first"
        assert mgr.state.checklist[0].status == ITEM_COMPLETED
        assert mgr.state.checklist[0].evidence == "first done"
        # Other items still pending.
        assert mgr.state.checklist[1].status == ITEM_PENDING
        assert mgr.state.checklist[2].status == ITEM_PENDING


# ──────────────────────────────────────────────────────────────────────
# Continuation planner (Phase-C)
# ──────────────────────────────────────────────────────────────────────


class TestPlanContinuation:
    """Tests for the standalone plan_continuation() function."""

    def _make_state(self, goal="build a website", checklist_items=None):
        """Create a GoalState with a checklist for testing."""
        from hermes_cli.goals import GoalState, ChecklistItem, ITEM_PENDING

        items = []
        for text in (checklist_items or ["create homepage", "add navigation", "deploy"]):
            items.append(ChecklistItem(text=text, status=ITEM_PENDING, added_by="judge"))
        return GoalState(
            goal=goal,
            status="active",
            turns_used=3,
            max_turns=20,
            checklist=items,
            decomposed=True,
        )

    def test_none_state_returns_none(self):
        from hermes_cli.goals import plan_continuation

        result = plan_continuation(None, "some response", 10)
        assert result is None

    def test_empty_goal_returns_none(self):
        from hermes_cli.goals import plan_continuation

        state = self._make_state(goal="")
        result = plan_continuation(state, "some response", 10)
        assert result is None

    def test_no_checklist_returns_none(self):
        from hermes_cli.goals import GoalState, plan_continuation

        state = GoalState(goal="do something", status="active", checklist=[], decomposed=True)
        result = plan_continuation(state, "some response", 10)
        assert result is None

    def test_no_client_returns_none(self):
        from hermes_cli import goals

        state = self._make_state()
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(None, None)):
            result = goals.plan_continuation(state, "I built the homepage", 17)
        assert result is None

    def test_api_error_returns_none(self):
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = RuntimeError("timeout")
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "I built the homepage", 17)
        assert result is None

    def test_empty_response_returns_none(self):
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content=""))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "I built the homepage", 17)
        assert result is None

    def test_whitespace_only_response_returns_none(self):
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content="   \n  "))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "I built the homepage", 17)
        assert result is None

    def test_clean_instruction_returned(self):
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(
                content="Add the navigation bar to the homepage. Include links to About, Services, and Contact pages."
            ))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "I built the homepage", 17)
        assert result is not None
        assert "navigation" in result.lower()
        assert "homepage" in result.lower()

    def test_markdown_fence_stripped(self):
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(
                content="```\nAdd the navigation bar with links to About and Contact pages.\n```"
            ))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "homepage done", 17)
        assert result is not None
        assert result.startswith("Add")
        assert "```" not in result

    def test_wrapping_quotes_stripped(self):
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(
                content='"Add the navigation bar to the homepage."'
            ))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "homepage done", 17)
        assert result is not None
        assert not result.startswith('"')
        assert not result.endswith('"')

    def test_long_response_truncated(self):
        from hermes_cli import goals
        from hermes_cli.goals import _PLANNER_MAX_RESPONSE_CHARS

        state = self._make_state()
        # Generate a response that exceeds the max chars.
        long_text = "Word " * 200  # ~1000 chars
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content=long_text))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "homepage done", 17)
        assert result is not None
        assert len(result) <= _PLANNER_MAX_RESPONSE_CHARS + 5  # +5 for "…" and rounding
        assert result.endswith("…")

    def test_checklist_block_includes_evidence(self):
        """The planner prompt should include evidence from completed items."""
        from hermes_cli import goals
        from hermes_cli.goals import ChecklistItem, ITEM_COMPLETED, ITEM_PENDING

        state = self._make_state(checklist_items=["first task", "second task"])
        state.checklist[0].status = ITEM_COMPLETED
        state.checklist[0].evidence = "file was created successfully"

        # Capture what gets sent to the planner.
        captured_kwargs = {}

        def capture_create(**kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(choices=[MagicMock(message=MagicMock(content="Do the second task."))])

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = capture_create
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "I did the first task", 17)

        assert result is not None
        # The user prompt should contain the evidence from the completed item.
        user_msg = captured_kwargs["messages"][1]["content"]
        assert "file was created successfully" in user_msg

    def test_turns_remaining_in_prompt(self):
        """The planner prompt should include the remaining turn budget."""
        from hermes_cli import goals

        state = self._make_state()
        state.turns_used = 15
        state.max_turns = 20

        captured_kwargs = {}

        def capture_create(**kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(choices=[MagicMock(message=MagicMock(content="Deploy now."))])

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = capture_create
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "built everything", 5)

        user_msg = captured_kwargs["messages"][1]["content"]
        assert "5 turn(s)" in user_msg

    def test_turns_remaining_clamped_to_zero(self):
        """Negative turns_remaining (shouldn't happen) is clamped to 0."""
        from hermes_cli import goals

        state = self._make_state()
        captured_kwargs = {}

        def capture_create(**kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(choices=[MagicMock(message=MagicMock(content="Stop."))])

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = capture_create
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            goals.plan_continuation(state, "built everything", -5)

        user_msg = captured_kwargs["messages"][1]["content"]
        assert "0 turn(s)" in user_msg

    def test_planner_uses_low_temperature(self):
        """Planner should use low temperature for deterministic output."""
        from hermes_cli import goals

        state = self._make_state()
        captured_kwargs = {}

        def capture_create(**kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(choices=[MagicMock(message=MagicMock(content="Do next thing."))])

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = capture_create
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            goals.plan_continuation(state, "progress", 17)

        assert captured_kwargs.get("temperature") == 0.2
        assert captured_kwargs.get("max_tokens") == 300

    def test_planner_uses_configured_timeout_when_not_explicit(self):
        """Planner should honor auxiliary.goal_planner.timeout via auxiliary_client."""
        from hermes_cli import goals

        state = self._make_state()
        captured_kwargs = {}

        def capture_create(**kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(choices=[MagicMock(message=MagicMock(content="Do next thing."))])

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = capture_create
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")), \
             patch("agent.auxiliary_client._get_task_timeout", return_value=7.5):
            goals.plan_continuation(state, "progress", 17)

        assert captured_kwargs.get("timeout") == 7.5

    def test_explicit_timeout_overrides_configured_timeout(self):
        """Explicit timeout argument should override auxiliary.goal_planner.timeout."""
        from hermes_cli import goals

        state = self._make_state()
        captured_kwargs = {}

        def capture_create(**kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(choices=[MagicMock(message=MagicMock(content="Do next thing."))])

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = capture_create
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")), \
             patch("agent.auxiliary_client._get_task_timeout", return_value=7.5):
            goals.plan_continuation(state, "progress", 17, timeout=3.0)

        assert captured_kwargs.get("timeout") == 3.0

    def test_timeout_config_failure_falls_back_to_default(self):
        """Broken timeout config path should fall back to DEFAULT_PLANNER_TIMEOUT."""
        from hermes_cli import goals
        from hermes_cli.goals import DEFAULT_PLANNER_TIMEOUT

        state = self._make_state()
        captured_kwargs = {}

        def capture_create(**kwargs):
            captured_kwargs.update(kwargs)
            return MagicMock(choices=[MagicMock(message=MagicMock(content="Do next thing."))])

        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = capture_create
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")), \
             patch("agent.auxiliary_client._get_task_timeout", side_effect=RuntimeError("bad config")):
            goals.plan_continuation(state, "progress", 17)

        assert captured_kwargs.get("timeout") == DEFAULT_PLANNER_TIMEOUT

    def test_malformed_choices_returns_none(self):
        """If the response structure is unexpected, return None."""
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(choices=[])
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "progress", 17)
        assert result is None

    def test_none_content_returns_none(self):
        """If message.content is None, return None."""
        from hermes_cli import goals

        state = self._make_state()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content=None))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            result = goals.plan_continuation(state, "progress", 17)
        assert result is None


class TestNextContinuationPromptPlanner:
    """Tests for GoalManager.next_continuation_prompt with the planner."""

    def test_no_last_response_uses_template(self, hermes_home):
        """Without last_response, falls back to existing template (backward compat)."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, ChecklistItem, ITEM_PENDING

        mgr = GoalManager(session_id="planner-sid-1")
        state = mgr.set("build a thing")
        state.checklist = [
            ChecklistItem(text="step 1", status=ITEM_PENDING, added_by="judge"),
            ChecklistItem(text="step 2", status=ITEM_PENDING, added_by="judge"),
        ]
        goals.save_goal(mgr.session_id, state)

        # No last_response argument → template fallback.
        prompt = mgr.next_continuation_prompt()
        assert prompt is not None
        assert "step 1" in prompt
        assert "Work on the unchecked items" in prompt

    def test_empty_last_response_uses_template(self, hermes_home):
        """Empty last_response falls back to template."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, ChecklistItem, ITEM_PENDING

        mgr = GoalManager(session_id="planner-sid-2")
        state = mgr.set("build a thing")
        state.checklist = [
            ChecklistItem(text="step 1", status=ITEM_PENDING, added_by="judge"),
        ]
        goals.save_goal(mgr.session_id, state)

        prompt = mgr.next_continuation_prompt(last_response="   ")
        assert prompt is not None
        assert "Work on the unchecked items" in prompt

    def test_planner_success_uses_planned_instruction(self, hermes_home):
        """When planner succeeds, the prompt contains the planned instruction."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, ChecklistItem, ITEM_PENDING

        mgr = GoalManager(session_id="planner-sid-3")
        state = mgr.set("build a website")
        state.checklist = [
            ChecklistItem(text="create homepage", status=ITEM_PENDING, added_by="judge"),
            ChecklistItem(text="add navigation", status=ITEM_PENDING, added_by="judge"),
        ]
        goals.save_goal(mgr.session_id, state)

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(
                content="Focus on creating the homepage HTML file with a basic layout."
            ))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            prompt = mgr.next_continuation_prompt(last_response="I set up the project structure.")

        assert prompt is not None
        assert "homepage" in prompt.lower()
        assert "[Continuing toward your standing goal]" in prompt
        assert "build a website" in prompt
        # Should NOT contain the generic template text.
        assert "Work on the unchecked items" not in prompt

    def test_planner_failure_falls_back_to_template(self, hermes_home):
        """When planner returns None, falls back to the existing template."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, ChecklistItem, ITEM_PENDING

        mgr = GoalManager(session_id="planner-sid-4")
        state = mgr.set("build a website")
        state.checklist = [
            ChecklistItem(text="create homepage", status=ITEM_PENDING, added_by="judge"),
        ]
        goals.save_goal(mgr.session_id, state)

        # Planner returns None (no client).
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(None, None)):
            prompt = mgr.next_continuation_prompt(last_response="I started working.")

        assert prompt is not None
        assert "Work on the unchecked items" in prompt

    def test_no_checklist_skips_planner(self, hermes_home):
        """Without a checklist, uses the freeform template — planner not called."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="planner-sid-5")
        mgr.set("do something")

        # Decompose failed → no checklist.
        prompt = mgr.next_continuation_prompt(last_response="I did some work.")
        assert prompt is not None
        assert "Take the next concrete step" in prompt

    def test_inactive_goal_returns_none(self, hermes_home):
        """Inactive goal returns None regardless of last_response."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="planner-sid-6")
        # No goal set.
        prompt = mgr.next_continuation_prompt(last_response="some work")
        assert prompt is None

    def test_preserves_gateway_detection_prefix(self, hermes_home):
        """The continuation prompt must start with the gateway detection prefix."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, ChecklistItem, ITEM_PENDING

        mgr = GoalManager(session_id="planner-sid-7")
        state = mgr.set("test goal")
        state.checklist = [
            ChecklistItem(text="step 1", status=ITEM_PENDING, added_by="judge"),
        ]
        goals.save_goal(mgr.session_id, state)

        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content="Do step 1."))]
        )
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "m")):
            prompt = mgr.next_continuation_prompt(last_response="started")

        assert prompt is not None
        assert prompt.startswith("[Continuing toward your standing goal]\n")


class TestPlannerInEvaluateAfterTurn:
    """Integration tests for the planner within evaluate_after_turn."""

    def test_evaluate_after_turn_includes_planned_prompt(self, hermes_home):
        """The Phase-B continuation prompt from evaluate_after_turn should use
        the planner when last_response is available.

        Regression guard: this must exercise a *post-decomposition* turn.
        The first turn after /goal set returns immediately after Phase-A
        decomposition and intentionally uses the static checklist template.
        """
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager, ChecklistItem, ITEM_PENDING

        mgr = GoalManager(session_id="planner-int-1", default_max_turns=20)
        state = mgr.set("build a website")
        state.decomposed = True
        state.checklist = [
            ChecklistItem(text="create homepage", status=ITEM_PENDING, added_by="judge"),
            ChecklistItem(text="add navigation", status=ITEM_PENDING, added_by="judge"),
            ChecklistItem(text="deploy", status=ITEM_PENDING, added_by="judge"),
        ]
        goals.save_goal(mgr.session_id, state)

        def fake_evaluate(state, last_response, **kw):
            return {"updates": [], "new_items": [], "reason": "more work needed"}, False

        fake_planner_client = MagicMock()
        fake_planner_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(
                content="Create the homepage with a hero section and contact form."
            ))]
        )

        with patch.object(goals, "evaluate_checklist", side_effect=fake_evaluate), \
             patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_planner_client, "m")):
            decision = mgr.evaluate_after_turn(
                "I created the project scaffolding.",
                messages=[{"role": "user", "content": "build a website"}, {"role": "assistant", "content": "ok"}],
            )

        assert decision["should_continue"] is True
        prompt = decision["continuation_prompt"]
        assert prompt is not None
        assert "hero section" in prompt
        assert "Work on the unchecked items" not in prompt

    def test_planner_failure_doesnt_affect_decision(self, hermes_home):
        """Planner failure should not change the should_continue decision."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="planner-int-2", default_max_turns=20)
        mgr.set("build something")

        checklist_items = [{"text": "step 1"}, {"text": "step 2"}]

        def fake_decompose(goal, **kw):
            return checklist_items, None

        def fake_evaluate(state, last_response, **kw):
            return {"updates": [], "new_items": [], "reason": "keep going"}, False

        # Planner fails — no client.
        with patch.object(goals, "decompose_goal", side_effect=fake_decompose), \
             patch.object(goals, "evaluate_checklist", side_effect=fake_evaluate), \
             patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(None, None)):
            decision = mgr.evaluate_after_turn("did step 1")

        # Decision should still say continue.
        assert decision["should_continue"] is True
        # But continuation prompt should be the template fallback.
        assert decision["continuation_prompt"] is not None
        assert "step 1" in decision["continuation_prompt"]

    def test_decompose_turn_uses_template_not_planner(self, hermes_home):
        """The first turn after /goal set (decompose) should use the
        template, not the planner — there's no agent work to plan against."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="planner-int-3", default_max_turns=20)
        mgr.set("do a thing")

        checklist_items = [{"text": "step 1"}, {"text": "step 2"}]

        def fake_decompose(goal, **kw):
            return checklist_items, None

        with patch.object(goals, "decompose_goal", side_effect=fake_decompose):
            decision = mgr.evaluate_after_turn("starting now")

        assert decision["verdict"] == "decompose"
        assert decision["should_continue"] is True
        # The decompose path calls next_continuation_prompt() without
        # last_response, so it should use the template.
        prompt = decision["continuation_prompt"]
        assert prompt is not None
        assert "Work on the unchecked items" in prompt


class TestPlannerClientHelper:
    """Tests for _get_planner_client."""

    def test_returns_client_on_success(self):
        from hermes_cli import goals

        fake_client = MagicMock()
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "model-x")):
            client, model = goals._get_planner_client()
        assert client is fake_client
        assert model == "model-x"

    def test_returns_none_on_import_error(self):
        from hermes_cli import goals

        with patch("agent.auxiliary_client.get_text_auxiliary_client", side_effect=ImportError("no module")):
            client, model = goals._get_planner_client()
        assert client is None
        assert model == ""

    def test_returns_none_when_client_is_none(self):
        from hermes_cli import goals

        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(None, None)):
            client, model = goals._get_planner_client()
        assert client is None
        assert model == ""

    def test_returns_none_when_model_is_empty(self):
        from hermes_cli import goals

        fake_client = MagicMock()
        with patch("agent.auxiliary_client.get_text_auxiliary_client", return_value=(fake_client, "")):
            client, model = goals._get_planner_client()
        assert client is None
        assert model == ""

    def test_uses_goal_planner_task_name(self):
        """The planner client should resolve from auxiliary.goal_planner config."""
        from hermes_cli import goals

        captured_task = {}

        def capture(task="", **kw):
            captured_task["task"] = task
            return (MagicMock(), "model")

        with patch("agent.auxiliary_client.get_text_auxiliary_client", side_effect=capture):
            goals._get_planner_client()

        assert captured_task.get("task") == "goal_planner"



# ──────────────────────────────────────────────────────────────────────
# Edge-case: _extract_json_object balanced-brace extraction
# ──────────────────────────────────────────────────────────────────────


class TestExtractJsonObject:
    def test_clean_json_object(self):
        from hermes_cli.goals import _extract_json_object
        result = _extract_json_object('{"done": true, "reason": "ok"}')
        assert result == {"done": True, "reason": "ok"}

    def test_json_with_surrounding_prose(self):
        from hermes_cli.goals import _extract_json_object
        raw = 'Looking at this response, I think {"done": false, "reason": "partial"} is correct.'
        result = _extract_json_object(raw)
        assert result == {"done": False, "reason": "partial"}

    def test_multiple_json_objects_extracts_first(self):
        """With multiple JSON objects, only the first balanced one is extracted."""
        from hermes_cli.goals import _extract_json_object
        raw = '{"analysis": "the agent did X"} and then {"done": true}'
        result = _extract_json_object(raw)
        assert result == {"analysis": "the agent did X"}

    def test_nested_json_objects(self):
        from hermes_cli.goals import _extract_json_object
        raw = '{"updates": [{"index": 1, "status": "completed"}], "reason": "ok"}'
        result = _extract_json_object(raw)
        assert result is not None
        assert result["reason"] == "ok"
        assert isinstance(result["updates"], list)

    def test_braces_inside_string_value(self):
        """Braces inside a JSON string must not confuse the parser."""
        from hermes_cli.goals import _extract_json_object
        raw = 'Analysis done. {"done": false, "reason": "use {x} syntax in template"}'
        result = _extract_json_object(raw)
        assert result == {"done": False, "reason": "use {x} syntax in template"}

    def test_markdown_fenced_json(self):
        from hermes_cli.goals import _extract_json_object
        raw = '```json\n{"done": true, "reason": "all good"}\n```'
        result = _extract_json_object(raw)
        assert result == {"done": True, "reason": "all good"}

    def test_empty_string_returns_none(self):
        from hermes_cli.goals import _extract_json_object
        assert _extract_json_object("") is None
        assert _extract_json_object(None) is None

    def test_no_braces_returns_none(self):
        from hermes_cli.goals import _extract_json_object
        assert _extract_json_object("no json here at all") is None

    def test_unclosed_brace_returns_none(self):
        from hermes_cli.goals import _extract_json_object
        assert _extract_json_object('{"done": true') is None

    def test_non_dict_json_returns_none(self):
        """A JSON array or primitive at top level is not a dict."""
        from hermes_cli.goals import _extract_json_object
        assert _extract_json_object('[1, 2, 3]') is None
        assert _extract_json_object('"just a string"') is None

    def test_malformed_json_inside_braces_returns_none(self):
        from hermes_cli.goals import _extract_json_object
        assert _extract_json_object('{not valid json}') is None


# ──────────────────────────────────────────────────────────────────────
# Edge-case: _parse_evaluate_response
# ──────────────────────────────────────────────────────────────────────


class TestParseEvaluateResponse:
    def test_empty_raw(self):
        from hermes_cli.goals import _parse_evaluate_response
        parsed, parse_failed = _parse_evaluate_response("")
        assert parse_failed is True
        assert parsed["updates"] == []
        assert parsed["new_items"] == []
        assert "empty" in parsed["reason"].lower()

    def test_non_json_raw(self):
        from hermes_cli.goals import _parse_evaluate_response
        parsed, parse_failed = _parse_evaluate_response("not json at all")
        assert parse_failed is True
        assert parsed["updates"] == []
        assert "not json" in parsed["reason"].lower()

    def test_missing_updates_field(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"new_items": [], "reason": "no updates field"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parse_failed is False
        assert parsed["updates"] == []
        assert parsed["reason"] == "no updates field"

    def test_non_integer_index_skipped(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"updates": [{"index": "abc", "status": "completed", "evidence": "x"}], "new_items": [], "reason": "r"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parse_failed is False
        assert parsed["updates"] == []

    def test_non_terminal_status_skipped(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"updates": [{"index": 1, "status": "pending", "evidence": "x"}], "new_items": [], "reason": "r"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parse_failed is False
        assert parsed["updates"] == []

    def test_non_dict_update_item_skipped(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"updates": ["not a dict", 42, null], "new_items": [], "reason": "r"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parse_failed is False
        assert parsed["updates"] == []

    def test_string_new_items_normalized(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"updates": [], "new_items": ["string item", {"text": "dict item"}], "reason": "r"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parse_failed is False
        assert len(parsed["new_items"]) == 2
        assert parsed["new_items"][0] == {"text": "string item"}
        assert parsed["new_items"][1] == {"text": "dict item"}

    def test_empty_new_item_text_skipped(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"updates": [], "new_items": [{"text": ""}, {"text": "   "}], "reason": "r"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parse_failed is False
        assert parsed["new_items"] == []

    def test_one_based_to_zero_based_conversion(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"updates": [{"index": 1, "status": "completed", "evidence": "x"}, {"index": 5, "status": "impossible", "evidence": "y"}], "new_items": [], "reason": "r"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert [u["index"] for u in parsed["updates"]] == [0, 4]

    def test_evidence_defaults_to_none_when_empty(self):
        from hermes_cli.goals import _parse_evaluate_response
        raw = '{"updates": [{"index": 1, "status": "completed"}], "new_items": [], "reason": "r"}'
        parsed, parse_failed = _parse_evaluate_response(raw)
        assert parsed["updates"][0]["evidence"] is None


# ──────────────────────────────────────────────────────────────────────
# Edge-case: _parse_decompose_response
# ──────────────────────────────────────────────────────────────────────


class TestParseDecomposeResponse:
    def test_empty_raw(self):
        from hermes_cli.goals import _parse_decompose_response
        items, parse_failed = _parse_decompose_response("")
        assert items == []
        assert parse_failed is True

    def test_non_json_raw(self):
        from hermes_cli.goals import _parse_decompose_response
        items, parse_failed = _parse_decompose_response("not json")
        assert items == []
        assert parse_failed is True

    def test_missing_checklist_field(self):
        from hermes_cli.goals import _parse_decompose_response
        items, parse_failed = _parse_decompose_response('{"other": "data"}')
        assert items == []
        assert parse_failed is True

    def test_non_list_checklist(self):
        from hermes_cli.goals import _parse_decompose_response
        items, parse_failed = _parse_decompose_response('{"checklist": "not a list"}')
        assert items == []
        assert parse_failed is True

    def test_string_items_normalized(self):
        from hermes_cli.goals import _parse_decompose_response
        raw = '{"checklist": ["first item", "second item"]}'
        items, parse_failed = _parse_decompose_response(raw)
        assert parse_failed is False
        assert len(items) == 2
        assert items[0] == {"text": "first item"}

    def test_dict_items_extracted(self):
        from hermes_cli.goals import _parse_decompose_response
        raw = '{"checklist": [{"text": "a"}, {"text": "b"}]}'
        items, parse_failed = _parse_decompose_response(raw)
        assert parse_failed is False
        assert items == [{"text": "a"}, {"text": "b"}]

    def test_empty_text_items_skipped(self):
        from hermes_cli.goals import _parse_decompose_response
        raw = '{"checklist": [{"text": ""}, {"text": "   "}, "", {"text": "valid"}]}'
        items, parse_failed = _parse_decompose_response(raw)
        assert parse_failed is False
        assert items == [{"text": "valid"}]

    def test_non_dict_non_string_items_skipped(self):
        from hermes_cli.goals import _parse_decompose_response
        raw = '{"checklist": [42, null, true, {"text": "ok"}]}'
        items, parse_failed = _parse_decompose_response(raw)
        assert parse_failed is False
        assert items == [{"text": "ok"}]


# ──────────────────────────────────────────────────────────────────────
# Edge-case: DONE-verification gate
# ──────────────────────────────────────────────────────────────────────


class TestDoneVerificationGate:
    def test_done_rejected_when_items_still_pending(self, hermes_home):
        """Judge says DONE but checklist has non-terminal items → override to CONTINUE."""
        from hermes_cli import goals
        from hermes_cli.goals import (
            GoalManager, ChecklistItem, ITEM_PENDING, ITEM_COMPLETED,
            ADDED_BY_JUDGE,
        )

        mgr = GoalManager(session_id="done-gate-1", default_max_turns=20)
        mgr.set("build a website")
        mgr.state.decomposed = True
        mgr.state.checklist = [
            ChecklistItem(text="homepage", status=ITEM_COMPLETED, added_by=ADDED_BY_JUDGE),
            ChecklistItem(text="deploy", status=ITEM_PENDING, added_by=ADDED_BY_JUDGE),
        ]
        goals.save_goal(mgr.session_id, mgr.state)

        # Patch _evaluate_state_phase_b on the *instance* to return "done"
        # even though checklist has a pending item.
        with patch.object(
            type(mgr), "_evaluate_state_phase_b",
            return_value=("done", "all done", False),
        ):
            d = mgr.evaluate_after_turn("finished!")

        # Should be overridden to CONTINUE because item 1 is still pending.
        assert d["verdict"] == "continue"
        assert d["should_continue"] is True
        assert "pending" in d["reason"].lower() or "not terminal" in d["reason"].lower()
        assert mgr.state.status == "active"

    def test_done_accepted_when_all_items_terminal(self, hermes_home):
        """Judge says DONE and all items are terminal → accepted."""
        from hermes_cli import goals
        from hermes_cli.goals import (
            GoalManager, ChecklistItem, ITEM_COMPLETED,
            ITEM_IMPOSSIBLE, ADDED_BY_JUDGE,
        )

        mgr = GoalManager(session_id="done-gate-2", default_max_turns=20)
        mgr.set("build a website")
        mgr.state.decomposed = True
        mgr.state.checklist = [
            ChecklistItem(text="homepage", status=ITEM_COMPLETED, added_by=ADDED_BY_JUDGE),
            ChecklistItem(text="deploy", status=ITEM_IMPOSSIBLE, added_by=ADDED_BY_JUDGE),
        ]
        goals.save_goal(mgr.session_id, mgr.state)

        with patch.object(
            type(mgr), "_evaluate_state_phase_b",
            return_value=("done", "all done or blocked", False),
        ):
            d = mgr.evaluate_after_turn("finished!")

        assert d["verdict"] == "done"
        assert d["should_continue"] is False
        assert mgr.state.status == "done"

    def test_done_accepted_when_no_checklist(self, hermes_home):
        """Freeform mode (no checklist) — judge says DONE → accepted."""
        from hermes_cli import goals
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="done-gate-3", default_max_turns=20)
        mgr.set("ship it")

        with patch.object(goals, "decompose_goal", return_value=([], "stub")),              patch.object(goals, "judge_goal_freeform", return_value=("done", "shipped", False)):
            d = mgr.evaluate_after_turn("shipped!")

        assert d["verdict"] == "done"
        assert mgr.state.status == "done"


# ──────────────────────────────────────────────────────────────────────
# Edge-case: resume(reset_budget=False)
# ──────────────────────────────────────────────────────────────────────


class TestResumeBudgetControl:
    def test_resume_preserves_turn_count_when_reset_budget_false(self, hermes_home):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="resume-budget-1")
        mgr.set("g")
        mgr.state.turns_used = 5
        mgr.pause("test")
        assert mgr.state.turns_used == 5

        mgr.resume(reset_budget=False)
        assert mgr.state.status == "active"
        assert mgr.state.turns_used == 5  # preserved

    def test_resume_resets_turn_count_by_default(self, hermes_home):
        from hermes_cli.goals import GoalManager

        mgr = GoalManager(session_id="resume-budget-2")
        mgr.set("g")
        mgr.state.turns_used = 5
        mgr.pause("test")

        mgr.resume()
        assert mgr.state.status == "active"
        assert mgr.state.turns_used == 0  # reset


# ──────────────────────────────────────────────────────────────────────
# Edge-case: mark_subgoal with invalid status
# ──────────────────────────────────────────────────────────────────────


class TestMarkSubgoalEdgeCases:
    def test_mark_subgoal_rejects_invalid_status(self, hermes_home):
        from hermes_cli.goals import GoalManager
        mgr = GoalManager(session_id="mark-invalid-1")
        mgr.set("g")
        mgr.add_subgoal("a")
        with pytest.raises(ValueError, match="status must be one of"):
            mgr.mark_subgoal(1, "bogus_status")

    def test_mark_subgoal_sets_completed_at_on_terminal(self, hermes_home):
        from hermes_cli.goals import GoalManager, ITEM_COMPLETED
        mgr = GoalManager(session_id="mark-ts-1")
        mgr.set("g")
        mgr.add_subgoal("a")
        item = mgr.mark_subgoal(1, "completed")
        assert item.completed_at is not None
        assert item.evidence == "marked by user"

    def test_mark_subgoal_clears_completed_at_on_undo(self, hermes_home):
        from hermes_cli.goals import GoalManager, ITEM_PENDING
        mgr = GoalManager(session_id="mark-ts-2")
        mgr.set("g")
        mgr.add_subgoal("a")
        mgr.mark_subgoal(1, "completed")
        assert mgr.state.checklist[0].completed_at is not None
        mgr.mark_subgoal(1, "pending")
        assert mgr.state.checklist[0].completed_at is None


# ──────────────────────────────────────────────────────────────────────
# Edge-case: ChecklistItem.from_dict
# ──────────────────────────────────────────────────────────────────────


class TestChecklistItemFromDict:
    def test_empty_text_gets_placeholder(self):
        from hermes_cli.goals import ChecklistItem
        item = ChecklistItem.from_dict({"text": ""})
        assert item.text == "(empty item)"

    def test_missing_text_gets_placeholder(self):
        from hermes_cli.goals import ChecklistItem
        item = ChecklistItem.from_dict({})
        assert item.text == "(empty item)"

    def test_invalid_status_defaults_to_pending(self):
        from hermes_cli.goals import ChecklistItem, ITEM_PENDING
        item = ChecklistItem.from_dict({"text": "x", "status": "bogus"})
        assert item.status == ITEM_PENDING

    def test_invalid_added_by_defaults_to_judge(self):
        from hermes_cli.goals import ChecklistItem, ADDED_BY_JUDGE
        item = ChecklistItem.from_dict({"text": "x", "added_by": "bogus"})
        assert item.added_by == ADDED_BY_JUDGE

    def test_missing_optional_fields_default_safely(self):
        from hermes_cli.goals import ChecklistItem, ITEM_PENDING, ADDED_BY_JUDGE
        item = ChecklistItem.from_dict({"text": "x"})
        assert item.status == ITEM_PENDING
        assert item.added_by == ADDED_BY_JUDGE
        assert item.added_at == 0.0
        assert item.completed_at is None
        assert item.evidence is None

    def test_completed_at_zero_treated_as_none(self):
        from hermes_cli.goals import ChecklistItem
        item = ChecklistItem.from_dict({"text": "x", "completed_at": None})
        assert item.completed_at is None

    def test_completed_at_has_value(self):
        from hermes_cli.goals import ChecklistItem
        item = ChecklistItem.from_dict({"text": "x", "completed_at": 1234.5})
        assert item.completed_at == 1234.5


# ──────────────────────────────────────────────────────────────────────
# Edge-case: GoalState.from_json
# ──────────────────────────────────────────────────────────────────────


class TestGoalStateFromJson:
    def test_completely_empty_json(self):
        from hermes_cli.goals import GoalState, GoalStatus, DEFAULT_MAX_TURNS
        state = GoalState.from_json("{}")
        assert state.goal == ""
        assert state.status == GoalStatus.ACTIVE.value
        assert state.turns_used == 0
        assert state.max_turns == DEFAULT_MAX_TURNS
        assert state.checklist == []
        assert state.decomposed is False

    def test_malformed_checklist_items_skipped(self):
        from hermes_cli.goals import GoalState
        raw = '{"goal": "g", "checklist": ["not a dict", 42, {"text": "valid"}]}'
        state = GoalState.from_json(raw)
        assert len(state.checklist) == 1
        assert state.checklist[0].text == "valid"

    def test_none_checklist_becomes_empty(self):
        from hermes_cli.goals import GoalState
        raw = '{"goal": "g", "checklist": null}'
        state = GoalState.from_json(raw)
        assert state.checklist == []

    def test_numeric_fields_coerced_from_strings(self):
        from hermes_cli.goals import GoalState
        raw = '{"goal": "g", "turns_used": "5", "max_turns": "10"}'
        state = GoalState.from_json(raw)
        assert state.turns_used == 5
        assert state.max_turns == 10

    def test_none_numeric_fields_default_safely(self):
        from hermes_cli.goals import GoalState, DEFAULT_MAX_TURNS
        raw = '{"goal": "g", "turns_used": null, "max_turns": null}'
        state = GoalState.from_json(raw)
        assert state.turns_used == 0
        assert state.max_turns == DEFAULT_MAX_TURNS


# ──────────────────────────────────────────────────────────────────────
# Edge-case: _safe_session_filename
# ──────────────────────────────────────────────────────────────────────


class TestSafeSessionFilename:
    def test_normal_session_id(self):
        from hermes_cli.goals import _safe_session_filename
        assert _safe_session_filename("abc-123") == "abc-123"

    def test_slashes_replaced(self):
        from hermes_cli.goals import _safe_session_filename
        result = _safe_session_filename("path/traversal")
        assert "/" not in result
        assert result == "path_traversal"

    def test_special_chars_replaced(self):
        from hermes_cli.goals import _safe_session_filename
        result = _safe_session_filename("a@b#c$d")
        assert "@" not in result
        assert "#" not in result
        assert "$" not in result

    def test_empty_string_returns_unknown(self):
        from hermes_cli.goals import _safe_session_filename
        assert _safe_session_filename("") == "unknown"
        assert _safe_session_filename(None) == "unknown"

    def test_length_bounded(self):
        from hermes_cli.goals import _safe_session_filename
        long_id = "a" * 200
        result = _safe_session_filename(long_id)
        assert len(result) <= 128

    def test_preserves_dots_and_dashes(self):
        from hermes_cli.goals import _safe_session_filename
        result = _safe_session_filename("session.v1-test")
        assert result == "session.v1-test"


# ──────────────────────────────────────────────────────────────────────
# Edge-case: _judge_read_file
# ──────────────────────────────────────────────────────────────────────


class TestJudgeReadFileEdgeCases:
    def test_empty_path_returns_error(self, hermes_home):
        from hermes_cli.goals import _judge_read_file
        import json as json_mod
        result = json_mod.loads(_judge_read_file(""))
        assert "error" in result

    def test_nonexistent_file_returns_error(self, hermes_home, tmp_path):
        from hermes_cli.goals import _judge_read_file
        import json as json_mod
        result = json_mod.loads(_judge_read_file(str(tmp_path / "nope.json"), allowed_path=tmp_path / "nope.json"))
        assert "error" in result
        assert "not found" in result["error"]

    def test_char_cap_truncates_output(self, hermes_home, tmp_path):
        from hermes_cli.goals import _judge_read_file, _JUDGE_READ_FILE_MAX_CHARS
        import json as json_mod
        big = tmp_path / "big.json"
        big.write_text("x" * (_JUDGE_READ_FILE_MAX_CHARS + 10000))
        result = json_mod.loads(_judge_read_file(str(big), allowed_path=big))
        assert "truncated" in result["content"].lower() or len(result["content"]) <= _JUDGE_READ_FILE_MAX_CHARS + 50

    def test_unrestricted_when_no_allowed_path(self, hermes_home, tmp_path):
        from hermes_cli.goals import _judge_read_file
        import json as json_mod
        f = tmp_path / "test.json"
        f.write_text("hello")
        result = json_mod.loads(_judge_read_file(str(f)))
        assert "error" not in result
        assert "hello" in result["content"]


# ──────────────────────────────────────────────────────────────────────
# Edge-case: _coerce_goal_status / _coerce_goal_verdict
# ──────────────────────────────────────────────────────────────────────


class TestCoerceEnums:
    def test_coerce_goal_status_valid(self):
        from hermes_cli.goals import _coerce_goal_status, GoalStatus
        assert _coerce_goal_status("active") is GoalStatus.ACTIVE
        assert _coerce_goal_status("paused") is GoalStatus.PAUSED
        assert _coerce_goal_status("done") is GoalStatus.DONE
        assert _coerce_goal_status("cleared") is GoalStatus.CLEARED

    def test_coerce_goal_status_invalid_returns_none(self):
        from hermes_cli.goals import _coerce_goal_status
        assert _coerce_goal_status("bogus") is None
        assert _coerce_goal_status("") is None
        assert _coerce_goal_status(None) is None

    def test_coerce_goal_verdict_valid(self):
        from hermes_cli.goals import _coerce_goal_verdict, GoalVerdict
        assert _coerce_goal_verdict("continue") is GoalVerdict.CONTINUE
        assert _coerce_goal_verdict("done") is GoalVerdict.DONE
        assert _coerce_goal_verdict("decompose") is GoalVerdict.DECOMPOSE
        assert _coerce_goal_verdict("inactive") is GoalVerdict.INACTIVE
        assert _coerce_goal_verdict("skipped") is GoalVerdict.SKIPPED

    def test_coerce_goal_verdict_invalid_defaults_to_continue(self):
        from hermes_cli.goals import _coerce_goal_verdict, GoalVerdict
        assert _coerce_goal_verdict("bogus") is GoalVerdict.CONTINUE
        assert _coerce_goal_verdict("") is GoalVerdict.CONTINUE
        assert _coerce_goal_verdict(None) is GoalVerdict.CONTINUE


# ──────────────────────────────────────────────────────────────────────
# Edge-case: GoalDecision with None status
# ──────────────────────────────────────────────────────────────────────


class TestGoalDecisionEdgeCases:
    def test_none_status_serializes_to_none(self):
        from hermes_cli.goals import GoalDecision, GoalVerdict
        d = GoalDecision(
            status=None,
            should_continue=False,
            continuation_prompt=None,
            verdict=GoalVerdict.INACTIVE,
            reason="no goal",
        )
        assert d.to_dict()["status"] is None
        assert d["status"] is None

    def test_values_returns_all_fields(self):
        from hermes_cli.goals import GoalDecision, GoalStatus, GoalVerdict
        d = GoalDecision(
            status=GoalStatus.ACTIVE,
            should_continue=True,
            continuation_prompt="keep going",
            verdict=GoalVerdict.CONTINUE,
            reason="more work",
            message="visible",
        )
        vals = list(d.values())
        assert len(vals) == 6
        assert "active" in vals
        assert True in vals


# ──────────────────────────────────────────────────────────────────────
# Edge-case: _truncate
# ──────────────────────────────────────────────────────────────────────


class TestTruncate:
    def test_short_text_unchanged(self):
        from hermes_cli.goals import _truncate
        assert _truncate("hello", 10) == "hello"

    def test_long_text_truncated(self):
        from hermes_cli.goals import _truncate
        result = _truncate("hello world", 5)
        assert result == "hello… [truncated]"

    def test_empty_text(self):
        from hermes_cli.goals import _truncate
        assert _truncate("", 10) == ""
        assert _truncate(None, 10) == ""
