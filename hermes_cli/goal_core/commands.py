"""Slash command handlers and CLI bridge code.

Extracted from goals.py to reduce monolith size. Contains:
- Slash command parsing and routing
- CLI goal command implementation
- TUI gateway goal handlers
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

# Import from goal_core.evaluation (not routing)

# Command aliases
GOAL_COMMAND_ALIASES = {
    "goals": "list",
    "goal": "status",
    "goal-status": "status",
    "goal-list": "list",
    "goal-clear": "clear",
    "goal-done": "done",
    "goal-pause": "pause",
    "goal-resume": "resume",
    "goal-stop": "stop",
}


def resolve_goal_command(command: str) -> str:
    """Resolve a command alias to its canonical form."""
    command = command.strip().lower()
    return GOAL_COMMAND_ALIASES.get(command, command)


def parse_goal_command_args(raw: str) -> Tuple[str, List[str], Dict[str, str]]:
    """Parse goal command arguments.

    Returns (action, positional_args, named_kwargs).
    """
    parts = raw.strip().split()
    if not parts:
        return "", [], {}

    action = resolve_goal_command(parts[0])
    args = []
    kwargs = {}

    for part in parts[1:]:
        if "=" in part:
            key, value = part.split("=", 1)
            kwargs[key.strip().lstrip("-")] = value.strip().strip('"').strip("'")
        else:
            args.append(part.strip())

    return action, args, kwargs


def format_goal_summary(state: "GoalState") -> str:
    """Format a goal state as a human-readable summary."""
    lines = []
    lines.append(f"Goal: {state.goal[:80]}")
    lines.append(f"Status: {state.status}")
    lines.append(f"Turns: {state.turns_used}/{state.max_turns}")

    if state.status == "paused" and state.paused_reason:
        lines.append(f"Paused: {state.paused_reason}")

    if state.checklist:
        total, completed, impossible, pending = state.checklist_counts()
        lines.append(f"Checklist: {completed}/{total} completed, {pending} pending")
        if impossible > 0:
            lines.append(f"  ({impossible} marked impossible)")

    if state.last_verdict:
        lines.append(f"Last verdict: {state.last_verdict}")

    if state.consecutive_evidence_loops > 0:
        lines.append(f"⚠ Evidence loops: {state.consecutive_evidence_loops}")

    if state.consecutive_missing_evidence_loops > 0:
        lines.append(f"⚠ Missing evidence loops: {state.consecutive_missing_evidence_loops}")

    return "\n".join(lines)


def format_goal_trace(state: "GoalState") -> str:
    """Format a full goal trace for display."""
    lines = []
    lines.append("=" * 60)
    lines.append(format_goal_summary(state))
    lines.append("=" * 60)

    if state.checklist:
        lines.append("\nChecklist:")
        for i, item in enumerate(state.checklist, 1):
            marker = "[X]" if item.status == "completed" else "[ ]"
            lines.append(f"  {i}. {marker} {item.text}")
            if item.resolved_by:
                lines.append(f"     resolved by: {item.resolved_by}")

    if state.evidence_ledger:
        lines.append(f"\nEvidence ledger ({len(state.evidence_ledger)} entries):")
        for entry in state.evidence_ledger[-10:]:
            badge = "✓" if entry.get("authoritative") else "○"
            source = entry.get("source", "unknown")
            summary = entry.get("summary", "")[:50]
            lines.append(f"  {badge} [{source}] {summary}")

    if state.last_judge_feedback:
        lines.append("\nJudge feedback:")
        for item_id, fb in state.last_judge_feedback.items():
            reason = fb.get("rejection_reason", "")
            if reason:
                lines.append(f"  - {reason[:80]}")

    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# CLI command helpers
# ─────────────────────────────────────────────────────────────────────────────


def build_goal_set_message(goal_text: str) -> str:
    """Build a formatted message for setting a goal."""
    return f"Setting goal: {goal_text[:100]}"


def build_goal_status_message(state: "GoalState") -> str:
    """Build a formatted status message."""
    return format_goal_summary(state)


def build_goal_trace_message(state: "GoalState") -> str:
    """Build a formatted trace message."""
    return format_goal_trace(state)


# ─────────────────────────────────────────────────────────────────────────────
# Goal action handlers
# ─────────────────────────────────────────────────────────────────────────────


def handle_goal_action(
    action: str,
    state: "GoalState",
    reason: str = "",
    actor: str = "user",
) -> Tuple[bool, str]:
    """Handle a goal action (pause, resume, clear, done).

    Returns (success, message).
    """
    action = resolve_goal_command(action)

    if action in ("pause", "stop"):
        state.status = "paused"
        state.paused_reason = reason or f"{actor}-paused"
        return True, f"Goal paused: {state.paused_reason}"

    if action in ("resume", "continue"):
        if state.status != "paused":
            return False, "Goal is not paused"
        state.status = "active"
        state.paused_reason = None
        return True, "Goal resumed"

    if action in ("clear", "reset"):
        state.status = "cleared"
        state.checklist = []
        state.subgoals = []
        state.decomposed = False
        state.last_judge_feedback = {}
        state.missing_evidence = []
        return True, "Goal cleared"

    if action in ("done", "complete", "finish"):
        state.status = "done"
        state.done_by = actor
        state.last_verdict = "done"
        state.last_reason = reason or f"{actor}-marked-done"
        return True, "Goal marked done"

    return False, f"Unknown action: {action}"


# ─────────────────────────────────────────────────────────────────────────────
# Checklist manipulation helpers
# ─────────────────────────────────────────────────────────────────────────────


def reorder_checklist(
    state: "GoalState",
    from_index: int,
    to_index: int,
) -> bool:
    """Reorder checklist items (1-based indices).

    Returns True if successful.
    """
    if from_index < 1 or from_index > len(state.checklist):
        return False
    if to_index < 1 or to_index > len(state.checklist):
        return False
    if from_index == to_index:
        return True

    item = state.checklist.pop(from_index - 1)
    state.checklist.insert(to_index - 1, item)
    return True


def add_checklist_item(
    state: "GoalState",
    text: str,
    added_by: str = "user",
) -> "ChecklistItem":
    """Add a new checklist item."""
    from hermes_cli.goal_core.types import ITEM_PENDING, ADDED_BY_USER

    if added_by == "user":
        by = ADDED_BY_USER
    else:
        by = added_by

    item = ChecklistItem(
        text=text,
        status=ITEM_PENDING,
        added_by=by,
        added_at=time.time(),
    )
    state.checklist.append(item)
    state.subgoals = [i.text for i in state.checklist]
    return item


def remove_checklist_item(
    state: "GoalState",
    index_1based: int,
) -> Optional["ChecklistItem"]:
    """Remove a checklist item by 1-based index.

    Returns the removed item or None.
    """
    if index_1based < 1 or index_1based > len(state.checklist):
        return None

    removed = state.checklist.pop(index_1based - 1)
    state.subgoals = [i.text for i in state.checklist]
    return removed


def mark_checklist_item(
    state: "GoalState",
    index_1based: int,
    status: str,
    actor: str = "user",
) -> Optional["ChecklistItem"]:
    """Mark a checklist item with a new status.

    Returns the updated item or None.
    """
    if index_1based < 1 or index_1based > len(state.checklist):
        return None

    item = state.checklist[index_1based - 1]
    item.status = status
    item.resolved_by = actor
    if status == "completed":
        item.completed_at = time.time()
    return item


# Import ChecklistItem at runtime to avoid circular import
ChecklistItem = None


def _ensure_checklist_item():
    global ChecklistItem
    if ChecklistItem is None:
        from hermes_cli.goals import ChecklistItem