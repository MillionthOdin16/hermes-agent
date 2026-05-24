"""GoalState methods, checklist manipulation, verdict helpers, and status transitions.

This module extracts GoalState's instance methods and related helpers from goals.py
to reduce the monolith size and improve maintainability.
"""
from __future__ import annotations

import time
from typing import List, Optional, Tuple

# Re-export types from goal_core.types for internal use
from hermes_cli.goal_core.types import (
    ITEM_COMPLETED,
    ITEM_IMPOSSIBLE,
    ITEM_MARKERS,
    TERMINAL_ITEM_STATUSES,
)

# Constants for evidence string truncation (mirrored from goals.py constants)
_EVIDENCE_STRING_CAP = 2000
_EVIDENCE_LIST_CAP = 20
_EVIDENCE_LEDGER_CAP = 50


def _sanitize_evidence_packet_text(text: str) -> str:
    """Truncate and sanitize evidence packet text."""
    if not text:
        return ""
    text = text.replace("\x00", "")
    return text[:_EVIDENCE_STRING_CAP]


# ─────────────────────────────────────────────────────────────────────────────
# Missing evidence helpers
# ─────────────────────────────────────────────────────────────────────────────


def _append_rejected_attempt(attempts: List[str], candidate: str) -> List[str]:
    """Append a rejected evidence candidate to the attempt history."""
    if not candidate:
        return attempts
    truncated = candidate[:500]
    if attempts and attempts[-1] == truncated:
        return attempts
    result = attempts + [truncated]
    return result[-5:]


# ─────────────────────────────────────────────────────────────────────────────
# GoalState method implementations (extracted from goals.py lines 1710-1918)
# ─────────────────────────────────────────────────────────────────────────────


def goalstate_checklist_counts(state: "GoalState") -> Tuple[int, int, int, int]:
    """Return (total, completed, impossible, pending)."""
    total = len(state.checklist)
    completed = sum(1 for it in state.checklist if it.status == ITEM_COMPLETED)
    impossible = sum(1 for it in state.checklist if it.status == ITEM_IMPOSSIBLE)
    pending = total - completed - impossible
    return total, completed, impossible, pending


def goalstate_all_terminal(state: "GoalState") -> bool:
    """True iff at least one item exists and every item is in a terminal status."""
    if not state.checklist:
        return False
    return all(it.status in TERMINAL_ITEM_STATUSES for it in state.checklist)


def goalstate_item_by_id(state: "GoalState", item_id: str) -> Optional["ChecklistItem"]:
    """Find a checklist item by its stable item_id. Returns None if not found."""
    for item in state.checklist:
        if item.item_id == item_id:
            return item
    return None


def goalstate_set_feedback(
    state: "GoalState",
    item_id: str,
    rejection_reason: str,
    expected_evidence: str = "",
) -> None:
    """Store judge feedback for a pending item, keyed by item_id."""
    state.last_judge_feedback[item_id] = {
        "rejection_reason": _sanitize_evidence_packet_text(
            str(rejection_reason or "")[:_EVIDENCE_STRING_CAP]
        ),
        "expected_evidence": _sanitize_evidence_packet_text(
            str(expected_evidence or "")[:_EVIDENCE_STRING_CAP]
        ),
    }


def goalstate_clear_feedback(state: "GoalState", item_id: str) -> None:
    """Clear judge feedback for an item that became terminal."""
    state.last_judge_feedback.pop(item_id, None)
    goalstate_clear_missing_evidence(state, item_id)


def goalstate_clear_missing_evidence(state: "GoalState", item_id: str) -> None:
    """Remove missing-evidence plan entries for a checklist item."""
    state.missing_evidence = [
        entry for entry in state.missing_evidence
        if entry.item_id != item_id
    ]


def _plan_missing_evidence_quality(
    checklist_text: str,
    rejection_reason: str,
    expected_evidence: str,
) -> Tuple[str, str]:
    """Compute evidence quality assessment and next action hint.

    Returns (evidence_quality, next_action).
    """
    # Heuristic: specific expected evidence = higher quality
    if expected_evidence and len(expected_evidence) > 20:
        quality = "specific"
        action = "Provide exactly what the judge requested."
    elif rejection_reason:
        quality = "generic"
        action = "Address the judge's rejection reason directly."
    else:
        quality = "vague"
        action = "Provide concrete, verifiable evidence."
    return quality, action


def goalstate_upsert_missing_evidence(
    state: "GoalState",
    item: "ChecklistItem",
    item_index: int,
    *,
    rejection_reason: str,
    expected_evidence: str = "",
    last_observed_evidence: str = "",
) -> None:
    """Create or refresh the missing-proof plan for a pending item."""
    now = time.time()
    safe_rejection = _sanitize_evidence_packet_text(
        str(rejection_reason or "")[:_EVIDENCE_STRING_CAP]
    )
    safe_expected = _sanitize_evidence_packet_text(
        str(expected_evidence or "")[:_EVIDENCE_STRING_CAP]
    )
    safe_observed = _sanitize_evidence_packet_text(
        str(last_observed_evidence or "")[:_EVIDENCE_STRING_CAP]
    )
    safe_checklist_text = _sanitize_evidence_packet_text(
        item.text[:_EVIDENCE_STRING_CAP]
    )
    evidence_quality, next_action = _plan_missing_evidence_quality(
        safe_checklist_text,
        safe_rejection,
        safe_expected,
    )
    safe_next_action = _sanitize_evidence_packet_text(
        next_action[:_EVIDENCE_STRING_CAP]
    )

    # Import MissingEvidence here to avoid circular imports
    from hermes_cli.goals import MissingEvidence

    for entry in state.missing_evidence:
        if entry.item_id == item.item_id:
            rejected_candidate = entry.last_observed_evidence or entry.rejection_reason
            entry.rejected_attempts = _append_rejected_attempt(
                entry.rejected_attempts,
                rejected_candidate,
            )
            entry.item_index = item_index
            entry.checklist_text = safe_checklist_text
            entry.rejection_reason = safe_rejection
            entry.expected_evidence = safe_expected
            entry.last_observed_evidence = safe_observed
            entry.evidence_quality = evidence_quality
            entry.next_action = safe_next_action
            entry.attempts += 1
            entry.updated_at = now
            return

    state.missing_evidence.append(
        MissingEvidence(
            item_id=item.item_id,
            item_index=item_index,
            checklist_text=safe_checklist_text,
            rejection_reason=safe_rejection,
            expected_evidence=safe_expected,
            last_observed_evidence=safe_observed,
            evidence_quality=evidence_quality,
            next_action=safe_next_action,
            rejected_attempts=[],
            attempts=1,
            updated_at=now,
        )
    )
    if len(state.missing_evidence) > 20:
        state.missing_evidence = state.missing_evidence[-20:]


def goalstate_clear_stale_feedback(state: "GoalState") -> None:
    """Remove feedback for items that no longer exist or are terminal."""
    valid_ids = {item.item_id for item in state.checklist}
    stale = [
        iid for iid, fb in state.last_judge_feedback.items()
        if iid not in valid_ids or (
            goalstate_item_by_id(state, iid) is not None
            and goalstate_item_by_id(state, iid).status in TERMINAL_ITEM_STATUSES
        )
    ]
    for iid in stale:
        state.last_judge_feedback.pop(iid, None)
    state.missing_evidence = [
        entry for entry in state.missing_evidence
        if entry.item_id in valid_ids
        and goalstate_item_by_id(state, entry.item_id) is not None
        and goalstate_item_by_id(state, entry.item_id).status not in TERMINAL_ITEM_STATUSES
    ]


def goalstate_render_missing_evidence_plan(state: "GoalState") -> str:
    """Render exact missing proof requests for the next continuation."""
    if not state.missing_evidence:
        return ""

    # Import MissingEvidence for type checking

    lines = ["", "Missing evidence plan:"]
    live_entries = [
        entry for entry in state.missing_evidence
        if goalstate_item_by_id(state, entry.item_id) is not None
        and goalstate_item_by_id(state, entry.item_id).status not in TERMINAL_ITEM_STATUSES
    ]
    for entry in live_entries[:5]:
        # Handle both MissingEvidence objects and dicts
        if hasattr(entry, 'item_index'):
            item_index = entry.item_index
            checklist_text = entry.checklist_text
            rejection_reason = entry.rejection_reason
            evidence_quality = entry.evidence_quality
            expected_evidence = entry.expected_evidence
            next_action = entry.next_action
            rejected_attempts = entry.rejected_attempts
            attempts = entry.attempts
        else:
            item_index = entry.get('item_index', 0)
            checklist_text = entry.get('checklist_text', '')
            rejection_reason = entry.get('rejection_reason', '')
            evidence_quality = entry.get('evidence_quality', '')
            expected_evidence = entry.get('expected_evidence', '')
            next_action = entry.get('next_action', '')
            rejected_attempts = entry.get('rejected_attempts', [])
            attempts = entry.get('attempts', 1)

        lines.append(f"  - [{item_index + 1}] {checklist_text}")
        if rejection_reason:
            lines.append(f"    Missing proof: {rejection_reason}")
        if evidence_quality:
            lines.append(f"    Evidence needed: {evidence_quality}")
        if expected_evidence:
            lines.append(f"    Provide exactly: {expected_evidence}")
        if next_action:
            lines.append(f"    Next action: {next_action}")
        if rejected_attempts:
            latest = "; ".join(rejected_attempts[-3:])
            lines.append(f"    Do not repeat: {latest}")
        if attempts > 1:
            lines.append(
                f"    This proof has been requested {attempts} times; "
                "do not repeat previously rejected generic evidence."
            )
    return "\n".join(lines) if len(lines) > 2 else ""


def goalstate_render_feedback_block(state: "GoalState") -> str:
    """Render judge feedback for pending items as a prompt block."""
    lines = []
    if state.last_mismatch_cited_session:
        lines.append("")
        lines.append("Active-goal mismatch warning:")
        lines.append(
            "  - The active goal is not complete. The cited session "
            f"'{state.last_mismatch_cited_session}' is not the active session."
        )
        lines.append(
            "    Use only the active goal checklist and provide evidence for unresolved items."
        )
    if state.last_judge_feedback:
        if not lines:
            lines.append("")
        lines.append("Blocking judge feedback:")
        for i, item in enumerate(state.checklist, start=1):
            fb = state.last_judge_feedback.get(item.item_id)
            if fb and item.status not in TERMINAL_ITEM_STATUSES:
                reason = fb.get("rejection_reason", "")
                expected = fb.get("expected_evidence", "")
                lines.append(f"  - [{i}] {item.text}")
                if reason:
                    lines.append(f"    Judge says: {reason}")
                if expected:
                    lines.append(f"    Expected evidence: {expected}")
    missing_plan = goalstate_render_missing_evidence_plan(state)
    if missing_plan:
        if not lines:
            lines.append("")
        lines.append(missing_plan)
    if len(lines) <= 1:
        return ""
    return "\n".join(lines)


def goalstate_render_checklist(
    state: "GoalState",
    *,
    numbered: bool = False,
) -> str:
    """Render the checklist as a human-readable string."""
    if not state.checklist:
        return "(empty)"
    lines = []
    for i, item in enumerate(state.checklist, start=1):
        marker = ITEM_MARKERS.get(item.status, "[?]")
        prefix = f"{i}. {marker}" if numbered else f"  {marker}"
        line = f"{prefix} {item.text}"
        if item.status == ITEM_IMPOSSIBLE and item.evidence:
            line += f" (impossible: {item.evidence})"
        lines.append(line)
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Verdict helpers
# ─────────────────────────────────────────────────────────────────────────────


def goalstate_is_done(state: "GoalState") -> bool:
    """True iff the goal status is 'done'."""
    return state.status == "done"


def goalstate_is_active(state: "GoalState") -> bool:
    """True iff the goal status is 'active'."""
    return state.status == "active"


def goalstate_is_paused(state: "GoalState") -> bool:
    """True iff the goal status is 'paused'."""
    return state.status == "paused"


def goalstate_is_terminal(state: "GoalState") -> bool:
    """True iff the goal is in a terminal state (done or cleared)."""
    return state.status in ("done", "cleared")


def goalstate_has_checklist(state: "GoalState") -> bool:
    """True iff the goal has at least one checklist item."""
    return len(state.checklist) > 0


def goalstate_is_exhausted(state: "GoalState") -> bool:
    """True iff the goal has used all available turns."""
    return state.turns_used >= state.max_turns


def goalstate_completion_ratio(state: "GoalState") -> float:
    """Return the ratio of completed items to total items (0-1)."""
    total, completed, _, _ = goalstate_checklist_counts(state)
    if total == 0:
        return 0.0
    return completed / total


# ─────────────────────────────────────────────────────────────────────────────
# Status transition helpers
# ─────────────────────────────────────────────────────────────────────────────


def goalstate_transition_to_active(state: "GoalState") -> None:
    """Transition goal to active status."""
    state.status = "active"


def goalstate_transition_to_paused(state: "GoalState", reason: str = "") -> None:
    """Transition goal to paused status with reason."""
    state.status = "paused"
    state.paused_reason = reason


def goalstate_transition_to_done(state: "GoalState", done_by: str = "judge") -> None:
    """Transition goal to done status."""
    state.status = "done"
    state.done_by = done_by


def goalstate_transition_to_cleared(state: "GoalState") -> None:
    """Transition goal to cleared status."""
    state.status = "cleared"
    state.checklist = []
    state.subgoals = []