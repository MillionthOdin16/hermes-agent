# Evaluation Routing Helpers Edge Case Review

**Date:** 2026-05-14
**Scope:** `route_goal_evaluation()` and `infer_goal_work_phase()` in `hermes_cli/goals.py`
**Risk Level:** Low (deterministic routing logic, no LLM calls, no state mutation)

---

## 1. Functions Reviewed

| Function | Line | Purpose |
|----------|------|---------|
| `route_goal_evaluation()` | 370-553 | Main routing: decides if judge should be called |
| `infer_goal_work_phase()` | 310-367 | Infers work phase for audit visibility |

## 2. Route Constants

| Constant | Value | Line |
|----------|-------|------|
| `ROUTE_CALL_JUDGE` | `"call_judge"` | 195 |
| `ROUTE_SKIP_NO_EVIDENCE` | `"skip_no_actionable_evidence"` | 196 |
| `ROUTE_SKIP_INTENT_ONLY` | `"skip_intent_only"` | 197 |
| `ROUTE_SKIP_BLOCKED_USER` | `"skip_blocked_user_input"` | 198 |
| `ROUTE_SKIP_BLOCKED_TOOLING` | `"skip_blocked_tooling"` | 199 |
| `ROUTE_SKIP_GOAL_INACTIVE` | `"skip_goal_inactive"` | 200 |

## 3. Edge Cases Found

### 3.1 Indentation Inconsistency (Low Risk)

**Lines:** 515, 523, 531

The `reason=` keyword argument is not indented to match surrounding code:

```python
# Line 511-518
    if re.search(r"https?://", response):
        return GoalEvaluationRoute(
            route=ROUTE_CALL_JUDGE,
            should_call_judge=True,
reason="response contains URL",        # <-- not indented
                evidence_present=True,
                phase=phase,
            )
```

**Impact:** Cosmetic only. Python accepts this. No behavioral change.
**Recommendation:** Fix indentation for readability.

### 3.2 Noop Length Threshold (Low Risk)

**Line:** 410

The noop check uses `len(response) < 80` before applying noop patterns. Responses like "OK, I understand. Will proceed with the next step." (62 chars) would be checked, but "OK, I understand. I will now proceed to implement the next part of the solution." (78 chars) would also be checked. However, "OK, I understand. I will now proceed to implement the next part of the solution for real." (89 chars) would skip the noop check entirely.

**Impact:** A noop response over 80 chars would fall through to the evidence verb check, potentially calling the judge unnecessarily. This is conservative (fail-open) so it's safe.
**Recommendation:** Consider bumping to 120 or removing the length guard since the patterns themselves are specific enough.

### 3.3 Evidence Verbs Match Intent (Low Risk)

**Line:** 213

The `_EVIDENCE_VERBS` pattern includes verbs like "created", "fixed", "built" but also matches "I will create", "I will fix" — which are intent, not completed work.

**Impact:** An intent-only response like "I will create the report" could route to `call_judge` instead of `skip_intent_only`. The judge would then evaluate and likely return CONTINUE with pending_reasons. Conservative (fail-open) behavior.
**Recommendation:** The noop/intent patterns are checked first (line 410, 537), so this only affects responses >80 chars that contain evidence verbs but no intent patterns. Low actual risk.

### 3.4 Blocked-User After Evidence Verbs (Medium Risk)

**Line:** 488

The blocked-user patterns are checked AFTER evidence verbs (line 474). A response like "I created the file but need the repo path to continue" would match evidence verbs first and route to `call_judge`, not `skip_blocked_user`.

**Impact:** The judge would evaluate the response and likely complete the "file created" item while adding a pending_reason for the missing path. This is actually correct behavior — the agent DID do work, so calling the judge is appropriate. The judge can then provide specific feedback about what's missing.
**Recommendation:** No change needed. The current priority order is correct.

### 3.5 Phase Inference vs Route Consistency (Low Risk)

**Lines:** 310-367 vs 370-553

`infer_goal_work_phase()` returns `PHASE_REVIEW` when `evidence.declares_completion` is True, even if checklist has non-terminal items. But `route_goal_evaluation()` always calls the judge when structured evidence is present.

**Impact:** The phase is for audit visibility only; it doesn't affect routing. No behavioral issue.
**Recommendation:** Document that phase is informational, not behavioral.

### 3.6 Conservative Default (No Risk)

**Line:** 547-553

The default route is `ROUTE_CALL_JUDGE` — if no skip condition matches, the judge is always called. This is the correct fail-open behavior.

**Impact:** None — this is intentional safety.
**Recommendation:** No change needed.

## 4. Input Flow Trace

```
evaluate_after_turn()
  → _evaluate_state_phase_b()
    → route_goal_evaluation(state, response, evidence, candidates)
      → Returns GoalEvaluationRoute
    ← If skip: increment judge_calls_skipped, return fast-path
    ← If call_judge: check loop guard → evaluate_checklist()
      → Builds prompt with parsed evidence + verifier candidates
      → Judge returns JSON with updates + pending_reasons
      → _parse_evaluate_response() converts 1-based to 0-based
      → _apply_checklist_updates() applies with stickiness
    → evaluate_after_turn() handles DONE gate, disagreement tracking
```

## 5. Pattern Groups Summary

| Pattern Group | Line | Count | Purpose |
|---------------|------|-------|---------|
| `_NOOP_PATTERNS` | 231 | 6 | Short acknowledgements |
| `_EVIDENCE_VERBS` | 213 | 1 | Verbs indicating concrete work |
| `_COMPLETION_CLAIM_PATTERNS` | 3633 | 8 | Completion claim detection |
| `_BLOCKED_USER_PATTERNS` | (referenced) | — | Agent needs user input |
| `_BLOCKED_TOOLING_PATTERNS` | (referenced) | — | Tooling/access failures |
| `_INTENT_PATTERNS` | (referenced) | — | Future work, not results |
| `_PLAN_PATTERNS` | (referenced) | — | Planning phase |
| `_EXPLORE_PATTERNS` | (referenced) | — | Research/exploration |
| `_VERIFY_PATTERNS` | (referenced) | — | Testing/verification |

## 6. Recommendations (Prioritized)

1. **Fix indentation** at lines 515, 523, 531 (cosmetic, low effort)
2. **Document** that phase is informational only
3. **Consider** increasing noop length threshold from 80 to 120
4. **No change** needed for evidence-verbs-matching-intent (conservative fail-open is correct)
5. **No change** needed for blocked-user ordering (current priority is correct)

## 7. Areas Not Reviewed

- `_COMPLETION_CLAIM_PATTERNS` regex precision (separate review)
- `_BLOCKED_USER_PATTERNS` / `_BLOCKED_TOOLING_PATTERNS` coverage
- Performance under adversarial input (not a concern for this use case)

---

**Conclusion:** The routing helpers are well-structured with correct fail-open behavior. The edge cases found are low-risk and mostly cosmetic. No security or correctness issues identified.
