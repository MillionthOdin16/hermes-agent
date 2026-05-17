# Goal System Milestone 8 Report

## Efficient Evaluation Routing, Event History, and Release-Candidate Robustness

**Date:** 2026-05-14
**Status:** Complete

---

## Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | New routing model, routing helper, audit fields, event log, fast-path continuation |
| `tests/hermes_cli/test_goals.py` | 12 new test classes, 76 new tests |

---

## 1. Evaluation Routing Model (Section 1)

### New Dataclass: `GoalEvaluationRoute`

**Location:** goals.py:247

**Fields (all 7 as specified):**
- `route: str` — one of: `call_judge`, `skip_no_actionable_evidence`, `skip_intent_only`, `skip_blocked_user_input`, `skip_blocked_tooling`, `skip_goal_inactive`
- `should_call_judge: bool` — True for call_judge, False for skip routes
- `should_continue: bool` — True for most routes, False for blocked-user and inactive
- `reason: str` — concise auditable reason
- `evidence_present: bool` — whether concrete evidence was detected
- `completion_claim_present: bool` — whether completion claim was detected
- `blocked: bool` — whether agent is blocked

---

## 2. Routing Helper (Section 2)

### `route_goal_evaluation(state, last_response, evidence=None, candidates=None)`

**Location:** goals.py:278

**Routing priority (highest to lowest):**
1. Goal inactive → `skip_goal_inactive`
2. Empty/whitespace response → `skip_no_actionable_evidence`
3. Structured evidence with content → `call_judge`
4. Verifier candidates present → `call_judge`
5. Completion claim patterns → `call_judge`
6. Evidence verbs (13 required + extras) → `call_judge`
7. URLs in response → `call_judge`
8. File paths in response → `call_judge`
9. Counts/reconciliations → `call_judge`
10. Blocked-user patterns → `skip_blocked_user_input`
11. Blocked-tooling patterns → `skip_blocked_tooling`
12. Intent-only patterns → `skip_intent_only`
13. Conservative default → `call_judge`

**Evidence verbs covered:** created, wrote, modified, updated, implemented, ran, tested, verified, deployed, generated, saved, fixed, produced (plus built, installed, configured, refactored, migrated, completed, delivered, shipped, launched, published, compiled, executed, passed, merged, resolved, patched, applied).

**Key properties:**
- Deterministic (no LLMs, no verifier tools)
- Conservative: never skips when evidence or claims are present
- Unit-testable
- Does not mutate checklist state

---

## 3. Wiring into GoalManager (Section 3)

**Location:** goals.py:4222-4248 (inside `_evaluate_state_phase_b`)

**Integration point:** After conversation dump, before policy building and `evaluate_checklist` call.

**Flow:**
1. Parse evidence and candidates (cheap, deterministic)
2. Call `route_goal_evaluation()`
3. Store routing audit in `state.last_evaluation_route`
4. Append event to `goal_event_log`
5. If skip: increment `judge_calls_skipped`, generate fast-path continuation, return
6. If call_judge: increment `judge_calls_made`, proceed to existing judge path

**Key properties:**
- Skip routes do NOT mark items complete
- Skip routes do NOT set done_by
- Skip routes do NOT increment re-decomposition counters
- Existing normal Phase-B judge path unchanged

---

## 4. Audit Fields (Section 4)

### New GoalState Fields

- `last_evaluation_route: Dict[str, Any]` — serialized GoalEvaluationRoute
- `judge_calls_made: int` — counter for judge calls
- `judge_calls_skipped: int` — counter for skipped evaluations
- `goal_event_log: List[Dict[str, Any]]` — capped event log (50 events)

**Backward compatibility:** Old JSON loads safely with defaults.

**Audit safety:** No raw response stored. No secrets in audit fields.

---

## 5. Event Log (Section 5)

### `_append_goal_event(state, event_type, data)`

**Location:** goals.py:1413

**Properties:**
- Capped at 50 events (`_MAX_EVENT_LOG`)
- Oldest events dropped when cap reached
- Each event includes: type, turn number, plus type-specific data
- No raw response, no fetched content, no secrets

**Event types:**
- `route` — evaluation routing decision
- `redecompose` — re-decomposition event (reason, new_item_count, redecompose_count)

---

## 6. Fast-Path Continuation (Section 6)

### `GoalManager._fast_path_continuation(route, state)`

**Location:** goals.py:4327

**Behavior by route:**
- `skip_intent_only` → "Your response described intention but did not report concrete action..."
- `skip_no_actionable_evidence` → "No actionable evidence was detected..."
- `skip_blocked_user_input` → `None` (stop autonomous continuation)
- `skip_blocked_tooling` → "Tooling or access failure detected..."

---

## 7. Release-Candidate Regression Suite (Section 7)

### Test Classes Added

| Class | Tests | Covers |
|-------|-------|--------|
| TestM8EvaluationRouteModel | 3 | Route constants, dataclass defaults, to_dict |
| TestM8RouteGoalEvaluation | 13 | All routing conditions: empty, whitespace, intent, blocked-user, blocked-tooling, evidence verbs, URLs, paths, counts, claims, structured evidence, candidates, inactive, conservative default |
| TestM8RoutingIntegration | 4 | Judge skipped for skip routes, judge called for evidence, skip doesn't complete items, skip doesn't set done_by |
| TestM8AuditFields | 7 | New fields exist, old JSON compat, serialization, counters, event log cap, event log serialization, no raw response |
| TestM8EventLog | 2 | Redecompose events recorded, no sensitive data |
| TestM8FastPathContinuation | 4 | Intent continuation, no-evidence continuation, blocked-user returns None, blocked-tooling continuation |
| TestM8ReleaseCandidateRegression | 10 | No shell tools, HTTP disabled by default, file tools disabled without roots, no verification_steps, no auto-completion, sensitive paths redacted, secret URLs redacted, stored evidence no secrets, audit no fetched content, candidates are claims not proof |
| TestM8EvidenceVerbRouting | 13 | Each of the 13 required evidence verbs individually routes to call_judge |
| TestM8RouteAuditFields | 6 | Route audit includes all required fields (route name, should_call_judge, reason, evidence_present, completion_claim_present, no raw response) |
| TestM8BlockedUserContinuation | 2 | Blocked-user returns None (no autonomous loop), should_continue=False |
| TestM8VerifierCandidatesRouting | 4 | URL/file/count/artifact candidates all trigger call_judge |
| TestM8NoAutoCompletion | 2 | Evidence parsing is read-only, routing doesn't complete items |
| TestM8NoShellTools | 2 | No run_command/shell/terminal/subprocess/execute in schemas or available tools |
| TestM8PendingReasonFlow | 2 | Pending reasons stored in last_judge_feedback, preserved after skip |

**Total new tests:** 76

---

## 8. Self-Audit (Section 8)

| Question | Answer |
|----------|--------|
| Did any skip route allow checklist completion? | **No** — skip routes return before `evaluate_checklist` is called |
| Can a completion claim bypass the judge? | **No** — completion claims always route to `call_judge` |
| Can structured evidence auto-complete items? | **No** — evidence parsing is read-only, only the judge can complete items |
| Can verifier candidates auto-call tools? | **No** — candidates only appear in judge prompt, tools called only within judge loop |
| Can judge tools run shell/terminal commands? | **No** — no shell/terminal/run_command/subprocess/execute tools exist in schemas |
| Can HTTP/file tools be exposed outside policy? | **No** — policy controls tool availability, `_judge_tool_schemas` enforces |
| Can raw credentials leak into judge prompts or stored evidence? | **No** — M7.1 sanitization applied, audit fields don't store raw response |
| Can stale feedback misrepresent the latest turn? | **No** — event log is append-only with turn numbers, skip routes don't touch feedback |
| Did all full relevant tests pass? | **Yes** — 857/857 |
| Known limitations that block RC? | **None identified** |

---

## 9. Full Test Results

```
tests/hermes_cli/test_goals.py:              829 passed
tests/cli/test_cli_goal_interrupt.py:          3 passed
tests/gateway/test_goal_verdict_send.py:       6 passed
tests/gateway/test_goal_status_notice.py:      8 passed
tests/gateway/test_goal_max_turns_config.py:   4 passed
tests/tui_gateway/test_goal_command.py:        7 passed
───────────────────────────────────────────────────
Total:                                        857 passed, 0 failed
```

---

## 10. Confirmations

- ✅ No auto-completion from parsed evidence
- ✅ No auto-verification (verifier tools only called within judge loop)
- ✅ No shell/terminal/run_command tools added
- ✅ No decomposition JSON contract change
- ✅ No verification_steps added
- ✅ All prior behavior preserved (M1-M7.1)

---

## 11. Known Limitations

1. **Pattern-based routing** — Routing uses regex patterns for intent/blocked/evidence detection. Novel phrasings may not match. Conservative default always calls judge.
2. **No LLM routing** — Routing is fully deterministic. Complex semantic understanding is not handled.
3. **Event log cap** — 50 events per goal. Long-running goals may lose early routing history.
4. **Fast-path continuation text** — Fixed templates, not dynamically generated based on goal context.

---

## 12. Recommendation

The goal system is ready for release-candidate testing. All milestones (M1-M8) are complete with comprehensive test coverage (857 tests). The routing layer is conservative by design: it only skips the judge when no actionable evidence is present, and always defers to the judge when evidence, claims, or candidates exist.

**Recommendation:** Proceed to release-candidate testing. Milestone 8.1 hardening may be needed based on real-world usage patterns, particularly around routing pattern tuning.
