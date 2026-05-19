# Goal System Loop Guard Audit Patch Report

**Date:** 2026-05-14
**Code Changes:** Yes — goals.py (loop guard + blocked check), test_goals.py (17 new tests)

---

## 1. Files Changed

- `hermes_cli/goals.py`: Loop guard moved before judge-called accounting; "blocked" check moved before disagreement tracking
- `tests/hermes_cli/test_goals.py`: 17 new tests (Phase-B integration + loop guard audit semantics)

## 2. Loop Guard Accounting Fix

**Problem:** Loop guard ran AFTER `judge_calls_made += 1` and `_append_goal_event("judge_called")`. If guard triggered, audit said judge was called but it wasn't.

**Fix:** Moved loop guard logic to BEFORE the judge-called accounting. When guard triggers:
- `judge_calls_skipped += 1` (not `judge_calls_made`)
- `last_judge_tool_calls = []` (clears stale audit)
- `last_verifier_policy` set to `{skipped: True, route: "loop_guard", available_tools: [], ...}`
- `last_completion_evidence` updated from current response
- `_append_goal_event("judge_skipped", ...)` emitted
- `_append_goal_event("loop_guard", ...)` emitted
- `judge_called` event NOT emitted

## 3. Loop Guard Stale-Audit Clearing

When the loop guard triggers, it clears:
- `state.last_judge_tool_calls = []`
- `state.last_verifier_policy = {"allow_http_tools": False, "file_roots_count": 0, "reason": "judge skipped: repeated identical evidence with no progress", "available_tools": [], "skipped": True, "route": "loop_guard"}`
- `state.last_completion_evidence` updated from current evidence

This prevents stale audit state from a prior judge turn from persisting when the guard fires.

## 4. Loop Guard Disagreement/Re-decomposition Behavior

**Problem:** Loop guard returned "continue" which could trigger `consecutive_done_disagreements` increment and re-decomposition when the response contained a completion claim.

**Fix:** 
1. Loop guard now returns "blocked" instead of "continue"
2. The "blocked" check in `evaluate_after_turn` was moved BEFORE the disagreement tracking and re-decomposition checks
3. When "blocked" is returned, the function exits early with `should_continue=False` — no disagreement tracking, no re-decomposition

The "blocked" path returns:
- `status=GoalStatus.ACTIVE` (goal stays active)
- `should_continue=False` (stops the loop)
- `continuation_prompt=None`
- `message="⏸ Goal waiting for user input: Goal stalled: ..."`

## 5. Full Phase-B Integration Tests

Added `TestPhaseBIntegration` class with tests exercising the full `evaluate_after_turn()` → `evaluate_checklist()` → `_parse_evaluate_response()` → `_apply_checklist_updates()` → `GoalDecision` path:

- **test_full_completion_path**: Judge completes all items → DONE, done_by="judge", resolved_by="judge"
- **test_partial_completion_path**: Judge completes some items → CONTINUE, pending items get feedback
- **test_parse_evaluate_response_1based_to_0based**: Raw JSON with 1-based indices converts to 0-based
- **test_parse_evaluate_response_invalid_indices**: Invalid indices ignored safely
- **test_evidence_stored_in_state**: Parsed evidence stored in state.last_completion_evidence
- **test_prompt_includes_bold_evidence**: Judge prompt includes parsed bold evidence summary, no parse warning, SEMANTIC MATCHING in system prompt

## 6. Prompt-Capture Test

`test_prompt_includes_bold_evidence` captures the actual messages sent to the LLM client and verifies:
- User prompt includes parsed evidence summary (checklist_items_addressed)
- User prompt does NOT include "no recognized section headers found"
- System prompt includes "SEMANTIC MATCHING"
- Pending_reasons instructions present

## 7. Full Test Results

```
tests/hermes_cli/test_goals.py:              978 passed
tests/cli/test_cli_goal_interrupt.py:          7 passed
tests/gateway/test_goal_verdict_send.py:       5 passed
tests/gateway/test_goal_status_notice.py:      4 passed
tests/gateway/test_goal_max_turns_config.py:   1 passed
tests/tui_gateway/test_goal_command.py:       11 passed
───────────────────────────────────────────────────
Total:                                       1006 passed, 0 failed
```

## 8. Confirmation: Completion Authority Remains Judge/User Only

- Loop guard does NOT mark items complete
- Loop guard does NOT mark goal done
- Loop guard returns "blocked" with should_continue=False
- Judge remains the sole authority for item completion
- User override semantics preserved

## 9. Confirmation: No Shell/Terminal Judge Tool Added

No shell, terminal, run_command, bash, or exec judge tool was added.

## 10. Known Limitations

1. The "blocked" message says "Goal waiting for user input" which is slightly misleading for a loop guard stall. The reason field contains the more specific "Goal stalled" message.
2. The loop guard threshold (3 consecutive identical evidence submissions) is hardcoded.
3. The loop guard hashes the full response, not just the evidence block. If the agent adds different preamble text but the same evidence, the hash changes and the guard resets.

## 11. Recommendation

**Continue real use.** The loop guard audit semantics are now correct: judge_calls_made/skipped accurately reflect whether the judge was called, stale audit state is cleared, and the guard does not trigger disagreement tracking or re-decomposition. Full Phase-B integration tests verify the end-to-end path.
