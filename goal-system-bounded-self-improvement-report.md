# Goal System Bounded Self-Improvement Report

**Date:** 2026-05-14
**Cycle:** Single bounded review/patch cycle

---

## 1. Evidence Reviewed

- **Real-use session: Routing helpers review** — 4-turn goal, 12 items, all safety checks passed
- **Loop guard sanitization patch** — centralized safe helper, all 3 persistence paths verified
- **Loop guard diagnostic** — loop guard returns "stalled" (distinct from "blocked")
- **Test suite** — 982 test functions, 1010 total across 6 files, all passing

## 2. Findings by Severity

### Blocker: None
### Important: None

### Minor

**M1.** Indentation at lines 515, 523, 531 — `reason=` at column 0. Cosmetic only.

**M2.** Noop length threshold (80 chars) at line 410. Conservative fail-open. Could bump to 120.

### Deferred

- Adaptive routing based on turn history
- Artifact freshness tracking
- Evidence quality scoring
- MCP verifier integrations
- Plugin observability

## 3. Whether Code Changes Were Made

**No code changes were made.** No Blocker or Important findings. All Minor findings are cosmetic or intentionally conservative.

## 4. Why No Changes Were Warranted

1. The system worked correctly in real use across all safety invariants.
2. All findings are cosmetic or intentionally conservative (fail-open).
3. No regression risk is justified for non-functional changes.
4. Test coverage is strong (982 test functions).

## 5. Patch Summary

N/A — no patches applied.

## 6. Tests Run

```
tests/hermes_cli/test_goals.py:              982 passed
tests/cli/test_cli_goal_interrupt.py:          7 passed
tests/gateway/test_goal_verdict_send.py:       5 passed
tests/gateway/test_goal_status_notice.py:      4 passed
tests/gateway/test_goal_max_turns_config.py:   1 passed
tests/tui_gateway/test_goal_command.py:       11 passed
───────────────────────────────────────────────────
Total:                                       1010 passed, 0 failed
```

## 7. Safety Invariants Checked

| Invariant | Verified | Evidence |
|-----------|----------|----------|
| ChecklistItem.item_id stability | ✓ | `_generate_item_id()` at line 105, `_legacy_item_id()` at line 110 |
| resolved_by/done_by provenance | ✓ | All 12 items in real-use session: resolved_by="judge", done_by="judge" |
| pending_reasons | ✓ | 9 pending reasons from Turn 2, all specific and actionable |
| Feedback-shaped continuation | ✓ | `render_feedback_block()` at line 1395 injects into continuation |
| COMPLETION EVIDENCE parsing | ✓ | `_parse_completion_evidence()` returns structured dict |
| No auto-completion from evidence | ✓ | Evidence passed to judge, judge decides. No direct checklist mutation. |
| No shell/terminal judge tools | ✓ | `_judge_tool_schemas()` only: read_file, http_status, http_get_text, file_exists, count_lines, read_text_file |
| Decomposition JSON contract | ✓ | `{updates, pending_reasons, new_items, reason}` unchanged |
| No verification_steps | ✓ | `grep verification_steps goals.py` returns 0 matches |
| Event log sanitization | ✓ | `_sanitize_event_string()` at line 1612 |
| Loop-guard stalled behavior | ✓ | Verdict "stalled" with message "⏸ Goal stalled: ..." |
| Sanitized evidence persistence | ✓ | `_completion_evidence_to_safe_dict()` used at lines 3996, 4780, 4821 |
| HTTP/file verifier policy gates | ✓ | `_judge_tool_schemas()` checks ctx.allow_http, ctx.allowed_file_roots |
| Old GoalState JSON compat | ✓ | `from_json()` handles missing fields with defaults |
| /goal and /subgoal behavior | ✓ | No changes to command interface |
| No paid APIs | ✓ | No MiniMax, Autoalbum, or external paid API calls |
| No broad refactor | ✓ | Only bounded review performed, no architectural changes |

## 8. Recommendation

**Continue using as-is.** No patches warranted. The goal system is functioning correctly across all safety invariants. Minor findings can be addressed opportunistically.

## Known Gaps

- Pattern regex precision for `_COMPLETION_CLAIM_PATTERNS` not deeply reviewed (separate scope)
- Adversarial input testing not performed (not a concern for deterministic routing)
