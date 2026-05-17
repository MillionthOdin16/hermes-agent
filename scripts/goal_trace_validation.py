#!/usr/bin/env python3
"""Deterministic goal-trace validation scenarios.

This script is intentionally read/diagnostic oriented. It uses the existing
GoalManager and mocked judge/decomposition calls to produce structured trace
snapshots without calling external APIs or creating a new completion path.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List
from unittest.mock import patch

from hermes_cli import goals as goals_mod
from hermes_cli.goals import (
    ADDED_BY_JUDGE,
    ITEM_COMPLETED,
    ITEM_PENDING,
    ChecklistItem,
    GoalManager,
    GoalState,
    GoalStatus,
    save_goal,
)


@contextmanager
def _isolated_hermes_home() -> Iterator[Path]:
    """Run scenarios against a temporary HERMES_HOME and clear cached DB handles."""
    old_home = os.environ.get("HERMES_HOME")
    with tempfile.TemporaryDirectory(prefix="hermes-goal-trace-validation-") as tmp:
        home = Path(tmp) / ".hermes"
        home.mkdir(parents=True, exist_ok=True)
        os.environ["HERMES_HOME"] = str(home)
        goals_mod._DB_CACHE.clear()
        try:
            yield home
        finally:
            goals_mod._DB_CACHE.clear()
            if old_home is None:
                os.environ.pop("HERMES_HOME", None)
            else:
                os.environ["HERMES_HOME"] = old_home


def _snapshot(label: str, manager: GoalManager, decision: Any = None) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "label": label,
        "trace": manager.trace_dict(),
    }
    if decision is not None:
        data["decision"] = {
            "verdict": getattr(getattr(decision, "verdict", None), "value", None),
            "should_continue": bool(getattr(decision, "should_continue", False)),
            "reason": str(getattr(decision, "reason", ""))[:240],
        }
    return data


def _scenario_simple_scope() -> Dict[str, Any]:
    manager = GoalManager("validation-simple", default_max_turns=4)
    manager.set("Say hello")

    with patch(
        "hermes_cli.goals.decompose_goal",
        return_value=([
            {"text": "Answer the user's question directly."},
        ], None),
    ):
        decision = manager.evaluate_after_turn("Hello.")

    return {
        "name": "simple_scope",
        "description": "A simple goal should decompose compactly and remain traceable.",
        "snapshots": [_snapshot("after_decomposition", manager, decision)],
    }


def _scenario_missing_evidence_to_done() -> Dict[str, Any]:
    manager = GoalManager("validation-missing-evidence", default_max_turns=5)
    manager.set("Update the release note and verify it")

    snapshots: List[Dict[str, Any]] = []
    with patch(
        "hermes_cli.goals.decompose_goal",
        return_value=([
            {"text": "Update the release note."},
            {"text": "Verify the release note update with exact command output."},
        ], None),
    ):
        decision = manager.evaluate_after_turn("I updated the release note.")
        snapshots.append(_snapshot("after_decomposition", manager, decision))

    with patch(
        "hermes_cli.goals.evaluate_checklist",
        return_value=({
            "updates": [{"index": 0, "status": ITEM_COMPLETED, "evidence": "release note updated"}],
            "pending_reasons": [
                {
                    "index": 1,
                    "rejection_reason": "verification was summarized but exact output was not shown",
                    "expected_evidence": "include the exact verification command and pass/fail output",
                }
            ],
            "new_items": [],
            "reason": "missing verification evidence",
        }, False),
    ):
        decision = manager.evaluate_after_turn(
            "I verified it with OPENAI_API_KEY in /home/opc/.env and everything passed."
        )
        snapshots.append(_snapshot("after_missing_evidence", manager, decision))

    with patch(
        "hermes_cli.goals.evaluate_checklist",
        return_value=({
            "updates": [{"index": 1, "status": ITEM_COMPLETED, "evidence": "pytest passed"}],
            "pending_reasons": [],
            "new_items": [],
            "reason": "all checklist items verified",
        }, False),
    ):
        decision = manager.evaluate_after_turn("Verification: venv/bin/pytest tests/hermes_cli/test_goals.py -q\n1 passed")
        snapshots.append(_snapshot("after_completion", manager, decision))

    return {
        "name": "missing_evidence_to_done",
        "description": "Missing evidence should appear in trace, then clear after accepted proof.",
        "snapshots": snapshots,
    }


def _scenario_active_goal_mismatch() -> Dict[str, Any]:
    active = GoalManager("validation-active-goal", default_max_turns=5)
    active.set("Complete the active Telegram goal")
    active.state.decomposed = True
    active.state.checklist = [
        ChecklistItem(
            text="Complete the active goal's actual work.",
            status=ITEM_PENDING,
            added_by=ADDED_BY_JUDGE,
            added_at=time.time(),
        )
    ]
    save_goal(active.session_id, active.state)

    temp = GoalManager("normal-task-validation", default_max_turns=2)
    temp._state = GoalState(goal="temporary diagnostic goal", status=GoalStatus.DONE.value, decomposed=True)
    save_goal(temp.session_id, temp.state)
    goals_dir = Path(os.environ["HERMES_HOME"]) / "goals"
    goals_dir.mkdir(parents=True, exist_ok=True)
    (goals_dir / "normal-task-validation.json").write_text("{}", encoding="utf-8")

    with patch("hermes_cli.goals.evaluate_checklist") as evaluate_mock:
        evaluate_mock.side_effect = AssertionError("active-goal mismatch must bypass judge evaluation")
        decision = active.evaluate_after_turn(
            "The goal is complete. normal-task-validation is done."
        )

    return {
        "name": "active_goal_mismatch",
        "description": "A known temporary session id must not satisfy the active goal.",
        "snapshots": [_snapshot("after_mismatch_claim", active, decision)],
    }


def run_validation() -> Dict[str, Any]:
    """Return a deterministic JSON-serializable validation report."""
    with _isolated_hermes_home():
        scenarios = [
            _scenario_simple_scope(),
            _scenario_missing_evidence_to_done(),
            _scenario_active_goal_mismatch(),
        ]
    return {
        "schema_version": 1,
        "generated_at": time.time(),
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
    }


def main() -> None:
    print(json.dumps(run_validation(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
