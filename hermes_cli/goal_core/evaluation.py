"""Judge evaluation logic, loop detection, evidence routing, and verdict determination.

Extracted from goals.py to reduce monolith size. Contains functions for:
- Judge response parsing and evaluation
- Loop detection and recovery
- Evidence routing decisions
- Verdict determination helpers
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from hermes_cli.goal_core.sanitization import truncate as _truncate

# Constants for evaluation
_MAX_LOOPS = 3
_MAX_MISSING_LOOPS = 3
_PARSE_FAILURE_THRESHOLD = 3


# ─────────────────────────────────────────────────────────────────────────────
# Judge response parsing
# ─────────────────────────────────────────────────────────────────────────────


def looks_like_truncated_json(raw: str) -> bool:
    """Check if response looks like truncated JSON."""
    stripped = raw.strip()
    return (
        stripped.startswith("{")
        and stripped.endswith("...")
    ) or (
        stripped.startswith("[")
        and stripped.endswith("...")
    )


def extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    """Attempt to extract a JSON object from a judge response.

    Handles common corruption patterns:
    - Trailing comma before closing brace
    - Unclosed strings
    - Markdown code fences
    """
    import json

    # Strip markdown code fences
    text = raw.strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]

    # Handle trailing comma
    text = re.sub(r",(\s*[}\]])", r"\1", text)

    # Try direct parse first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try to find JSON object in the text
    start = text.find("{")
    if start >= 0:
        # Find the matching closing brace
        depth = 0
        end = start
        for i, c in enumerate(text[start:], start):
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if depth == 0:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                pass

    return None


def parse_judge_response(raw: str) -> Tuple[bool, str, bool]:
    """Parse the freeform judge's reply. Fail-open to ``(False, "<reason>", parse_failed)``.

    Returns ``(done, reason, parse_failed)``. ``parse_failed`` is True when the
    judge returned output that couldn't be interpreted as the expected JSON
    verdict (empty body, prose, malformed JSON). Callers use that flag to
    auto-pause after N consecutive parse failures so a weak judge model
    doesn't silently burn the turn budget.
    """
    if not raw:
        return False, "judge returned empty response", True

    data = extract_json_object(raw)
    if data is None:
        return False, f"judge reply was not JSON: {_truncate(raw, 200)!r}", True

    done_val = data.get("done")
    if isinstance(done_val, str):
        done = done_val.strip().lower() in ("true", "yes", "1", "done")
    else:
        done = bool(done_val)
    reason = str(data.get("reason") or "").strip()
    if not reason:
        reason = "no reason provided"
    return done, reason, False


def parse_decompose_response(raw: str) -> Tuple[List[Dict[str, Any]], bool]:
    """Parse a decomposition response.

    Returns (items, is_fallback).
    items: List of {"text": ..., "status": "pending"}
    """

    # Try JSON array first
    obj = extract_json_object(raw)
    if obj:
        items_list = obj.get("items") or obj.get("checklist") or obj.get("subgoals")
        if isinstance(items_list, list) and items_list:
            result = []
            for item in items_list:
                if isinstance(item, dict):
                    result.append({
                        "text": str(item.get("text", item.get("description", ""))),
                        "status": "pending",
                    })
                elif isinstance(item, str):
                    result.append({"text": item, "status": "pending"})
            if result:
                return result, False

    # Fallback: split by bullet points
    lines = raw.strip().split("\n")
    items = []
    for line in lines:
        line = line.strip()
        if line.startswith("-") or line.startswith("*") or line.startswith("•"):
            text = line.lstrip("-*• ").strip()
            if text:
                items.append({"text": text, "status": "pending"})
        elif line and not line.startswith("#") and len(line) > 5:
            # Consider unbulleted lines as potential items
            pass

    return items, len(items) == 0


def split_bullets(raw: str) -> List[str]:
    """Split text into bullet items (handles -, *, •, and numeric 1. 2. formats)."""
    lines = raw.strip().split("\n")
    items = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        # Handle -, *, •
        if line.startswith("-") or line.startswith("*") or line.startswith("•"):
            text = re.sub(r"^[-*•]\s*", "", line).strip()
            if text:
                items.append(text)
        # Handle numbered items like "1. one" or "1) one"
        elif re.match(r"^\d+[.)]\s+", line):
            text = re.sub(r"^\d+[.)]\s+", "", line).strip()
            if text:
                items.append(text)
    return items


def parse_decomposition_text(raw: str) -> Tuple[List[str], str]:
    """Parse raw text into checklist items and remaining context.

    Returns (items, remaining_context).
    """
    lines = raw.strip().split("\n")
    items = []
    context_lines = []
    in_items = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        # Check for bullet marker
        is_bullet = stripped.startswith("-") or stripped.startswith("*") or stripped.startswith("•")
        is_numbered = bool(re.match(r"^\d+[.)]\s", stripped))

        if is_bullet or is_numbered:
            in_items = True
            if is_bullet:
                text = stripped.lstrip("-*• ").strip()
            else:
                text = re.sub(r"^\d+[.)]\s+", "", stripped).strip()
            if text:
                items.append(text)
        elif in_items:
            # Stop collecting items after first non-item line
            in_items = False

        if not in_items and stripped:
            context_lines.append(stripped)

    return items, "\n".join(context_lines)


def parse_evaluate_response(raw: str) -> Tuple[Dict[str, Any], bool]:
    """Parse a full evaluation response.

    Returns (evaluation_dict, is_fallback).
    evaluation_dict keys: done, reason, items_updated, feedback
    """
    obj = extract_json_object(raw)
    if obj:
        return {
            "done": bool(obj.get("done", False)),
            "reason": str(obj.get("reason", obj.get("message", ""))),
            "items_updated": obj.get("items_updated", []),
            "feedback": obj.get("feedback", {}),
            "missing_evidence": obj.get("missing_evidence", []),
        }, False

    # Fallback: simple keyword matching
    raw_lower = raw.lower().strip()
    done = "complete" in raw_lower or "done" in raw_lower or "finished" in raw_lower
    reason = raw[:200] if raw else "Parsed evaluation"

    return {
        "done": done,
        "reason": reason,
        "items_updated": [],
        "feedback": {},
        "missing_evidence": [],
    }, True


# ─────────────────────────────────────────────────────────────────────────────
# Loop detection
# ─────────────────────────────────────────────────────────────────────────────


def should_evaluate(state: "GoalState") -> Tuple[bool, str]:
    """Determine if we should run evaluation or skip.

    Returns (should_evaluate, skip_reason).
    """
    # Skip if already done or cleared
    if state.status in ("done", "cleared"):
        return False, "Goal already terminal"

    # Skip if explicitly paused
    if state.status == "paused":
        return False, "Goal is paused"

    # Skip on too many parse failures
    if state.consecutive_parse_failures >= _PARSE_FAILURE_THRESHOLD:
        return False, f"Too many parse failures ({state.consecutive_parse_failures})"

    # Skip on too many evidence loops
    if state.consecutive_evidence_loops >= _MAX_LOOPS:
        return False, f"Evidence loop detected ({state.consecutive_evidence_loops})"

    # Skip on too many missing evidence loops
    if state.consecutive_missing_evidence_loops >= _MAX_MISSING_LOOPS:
        return False, f"Missing evidence loop ({state.consecutive_missing_evidence_loops})"

    # Skip if exhausted turns
    if state.turns_used >= state.max_turns:
        return False, f"Turn limit reached ({state.turns_used}/{state.max_turns})"

    return True, ""


def check_evidence_loop(
    state: "GoalState",
    current_hash: Optional[str],
) -> Tuple[bool, str]:
    """Check if evidence has looped (same evidence repeated).

    Returns (is_loop, message).
    """
    if current_hash is None:
        # No previous hash, reset
        state.consecutive_evidence_loops = 0
        return False, ""

    if current_hash == state.last_evidence_hash:
        state.consecutive_evidence_loops += 1
        if state.consecutive_evidence_loops >= _MAX_LOOPS:
            return True, (
                f"Evidence loop detected: same evidence repeated "
                f"{state.consecutive_evidence_loops} times"
            )
    else:
        # Different evidence, reset counter
        state.consecutive_evidence_loops = 0

    state.last_evidence_hash = current_hash
    return False, ""


def check_missing_evidence_loop(
    state: "GoalState",
    current_hash: Optional[str],
) -> Tuple[bool, str]:
    """Check if missing evidence has looped.

    Returns (is_loop, message).
    """
    if current_hash is None:
        state.consecutive_missing_evidence_loops = 0
        return False, ""

    if current_hash == state.last_missing_evidence_hash:
        state.consecutive_missing_evidence_loops += 1
        if state.consecutive_missing_evidence_loops >= _MAX_MISSING_LOOPS:
            return True, (
                f"Missing evidence loop: same missing evidence "
                f"state repeated {state.consecutive_missing_evidence_loops} times"
            )
    else:
        state.consecutive_missing_evidence_loops = 0

    state.last_missing_evidence_hash = current_hash
    return False, ""


# ─────────────────────────────────────────────────────────────────────────────
# Evaluation routing
# ─────────────────────────────────────────────────────────────────────────────


def determine_evaluation_route(state: "GoalState") -> str:
    """Determine which evaluation route to use.

    Routes:
    - "decompose": Goal needs decomposition
    - "evaluate": Goal has checklist, evaluate progress
    - "done": Goal should be marked complete
    - "skip": Skip evaluation this turn
    """
    from hermes_cli.goal_core.types import GOAL_STATUS_ACTIVE

    # Check if goal is active
    if state.status != GOAL_STATUS_ACTIVE:
        return "skip"

    # Check if goal needs decomposition
    if not state.decomposed and state.turns_used == 0:
        return "decompose"

    # Check if all items are terminal (done)
    if state.all_terminal() if hasattr(state, 'all_terminal') else False:
        return "done"

    # Default: evaluate checklist
    return "evaluate"


def should_decompose(state: "GoalState") -> bool:
    """True if goal should go through decomposition phase."""
    return not state.decomposed


def should_redecompose(state: "GoalState") -> bool:
    """True if goal should go through re-decomposition."""
    return (
        state.redecompose_count < state.max_redecompositions
        and state.consecutive_done_disagreements >= 2
    )


# ─────────────────────────────────────────────────────────────────────────────
# Verdict helpers
# ─────────────────────────────────────────────────────────────────────────────


VERDICT_DONE = "done"
VERDICT_CONTINUE = "continue"
VERDICT_SKIPPED = "skipped"


def format_verdict(
    done: bool,
    reason: str,
    items_completed: int = 0,
    items_total: int = 0,
) -> Dict[str, Any]:
    """Format a verdict for storage in goal state."""
    verdict = VERDICT_DONE if done else VERDICT_CONTINUE
    return {
        "verdict": verdict,
        "reason": reason[:500] if reason else "",
        "items_completed": items_completed,
        "items_total": items_total,
        "timestamp": time.time(),
    }


def should_pause_goal(
    state: "GoalState",
    verdict: Dict[str, Any],
) -> Tuple[bool, str]:
    """Determine if goal should be auto-paused.

    Returns (should_pause, reason).
    """
    # Pause on turn exhaustion
    if state.turns_used >= state.max_turns:
        return True, "Turn limit reached"

    # Pause on evidence loop
    if state.consecutive_evidence_loops >= _MAX_LOOPS:
        return True, "Evidence loop detected"

    # Pause on missing evidence loop
    if state.consecutive_missing_evidence_loops >= _MAX_MISSING_LOOPS:
        return True, "Missing evidence loop"

    # Pause on too many parse failures
    if state.consecutive_parse_failures >= _PARSE_FAILURE_THRESHOLD:
        return True, "Judge response parsing failed repeatedly"

    # Pause on max redecompositions
    if state.redecompose_count >= state.max_redecompositions:
        return True, "Max re-decomposition attempts reached"

    return False, ""


def should_resume_goal(state: "GoalState") -> bool:
    """True if goal should be resumed."""
    if state.status != "paused":
        return False

    # Resume if explicitly resumed by user
    if state.paused_reason and state.paused_reason.startswith("user-"):
        return True

    # Could add more sophisticated logic here
    return True