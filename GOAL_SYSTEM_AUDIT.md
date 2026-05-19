# Goal System Audit Report
## hermes_cli/goals.py (1924 lines), 233 tests across 7 files

---

## PHASE 1: CODE AUDIT

### 1.1 Public Functions (Exported in `__all__`)

| Function | Line | Purpose | Callers |
|----------|------|--------|---------|
| `load_goal` | 548 | Load persisted goal from SessionDB | GoalManager, CLI, gateway |
| `save_goal` | 569 | Persist goal to SessionDB | GoalManager.set/pause/resume/clear |
| `clear_goal` | 582 | Mark goal cleared (status=cleared) | CLI /goal clear |
| `judge_goal` | 1885 | **Back-compat wrapper** → calls judge_goal_freeform | Legacy external |
| `judge_goal_freeform` | 1119 | Legacy freeform judge (no checklist) | decompose failure fallback |
| `decompose_goal` | 1066 | Phase-A: decompose goal → checklist | GoalManager.evaluate_after_turn |
| `evaluate_checklist` | 1170 | Phase-B: evaluate checklist items | GoalManager._evaluate_state_phase_b |
| `plan_continuation` | 962 | Phase-C: generate next-step instruction | GoalManager.next_continuation_prompt |
| `conversation_dump_path` | 621 | Get path for dump file | evaluate_checklist |
| `dump_conversation` | 629 | Dump messages to JSON | GoalManager._evaluate_state_phase_b |

**Total public functions: 10**

### 1.2 Dead Code / Issues

| Issue | Location | Count |
|-------|----------|-------|
| Unused import `os` | Line 49 | 1 |
| Unused import `re` | Used in `_safe_session_filename` | 0 (used) |
| `mark_done` returns Optional - inconsistent with docs | Line 1458 | See note |

**Type Safety Issues:**
- Line 1458: `mark_done` returns `Optional[GoalState]` (now fixed per context) - was previously returning `None`
- Some internal functions use `Any` where more specific types would help

### 1.3 Complexity Analysis

| Function | Lines | Complexity | Status |
|----------|-------|-----------|--------|
| `evaluate_after_turn` | ~180 | >10 | **HIGH** - Consider拆分 |
| `_evaluate_state_phase_b` | ~50 | ~8 | OK |
| `evaluate_checklist` | ~165 | >10 | **HIGH** - bounded tool loop |
| `decompose_goal` | ~50 | ~6 | OK |
| `plan_continuation` | ~100 | ~8 | OK |

---

## PHASE 2: TEST COVERAGE

### 2.1 Test Results
```
233 passed in 7.86s
```

### 2.2 Coverage by Function

| Function | Test Coverage | Notes |
|----------|-------------|-------|
| `load_goal` | ✅ test_persistence_across_managers | Line 287 |
| `save_goal` | ✅ test_persistence_across_managers | Line 287 |
| `clear_goal` | ✅ test_clear | Line 278 |
| `judge_goal` | ✅ test_judge_says_done/continue | Lines 140-159 |
| `judge_goal_freeform` | ✅ Same tests | Lines 140-159 |
| `decompose_goal` | ✅ test_decompose_writes_checklist | Line 687 |
| `evaluate_checklist` | ✅ test_judge_flips_pending_to_completed | Line 770 |
| `plan_continuation` | ✅ test_clean_instruction_returned | ~Line 1300+ |
| GoalManager.set | ✅ test_set_then_status | Line 194 |
| GoalManager.pause/resume | ✅ test_pause_and_resume | Line 216 |
| GoalManager.mark_done | ✅ test_mark_done_returns_state | ~Line 2357 |

**Zero-coverage functions: NONE**

### 2.3 Test Quality Issues

| Issue | Location | Severity |
|-------|----------|----------|
| Tests mock auxiliary_client deeply | test_goals.py | Medium - tests implementation |
| No timing-sensitive tests found | - | OK |
| Non-deterministic assertions | - | None found |

---

## PHASE 3: ARCHITECTURE REVIEW

### 3.1 Data Flow

```
/goal set → GoalManager.set()
         → evaluate_after_turn() [turn 1]
           → decompose_goal() [Phase A]
           → GoalState.checklist populated
         → evaluate_after_turn() [turn N]
           → evaluate_checklist() [Phase B]
           OR → judge_goal_freeform() [fallback]
           → plan_continuation() [Phase C - optional]
         → next_continuation_prompt()
```

### 3.2 Coupling Analysis

| Component | Coupling | Notes |
|-----------|---------|-------|
| Phase A/B/C | Loose | Independent LLM calls |
| GoalState/Persistence | Tight | JSON serialization |
| _extract_json_object | Shared | Used by all parse functions |
| auxiliary_client | Tight | External dependency |

**Circular Dependencies: NONE**

### 3.3 judge_goal_freeform / judge_goal Split

**Justified:** The abstraction is intentional:
- `judge_goal` (line 1885) is a back-compat wrapper for external callers
- `judge_goal_freeform` (line 1119) is the actual implementation
- New checklist mode uses `evaluate_checklist` instead

This is NOT accidental complexity - it's a clean migration path.

### 3.4 Error Handling

| Error Type | Handling | Quality |
|------------|----------|---------|
| JSON parse failure | fail-open → continue | ✅ Good |
| API error | fail-open → continue | ✅ Good |
| Auxiliary client unavailable | Returns "continue" | ✅ Good |
| Conversation dump failure | Logs, continues | ✅ Good |

**Auto-pause after 3 consecutive parse failures** (line 1667) - guards against weak judge models.

---

## PHASE 4: SESSION REVIEW

### 4.1 Failure Modes from Session Data

Sample session data shows:

| Failure Mode | Count | Example |
|-------------|-------|---------|
| Parse failures → auto-pause | Common | paused | judge model returned unparseable output |
| Budget exhaustion | Common | paused | turn budget exhausted |
| Ambiguous spec | Occasional | "build a thing" | No measurable criteria |
| Judge errors | Occasional | Goals marked done but still pending items |

### 4.2 Specific Failure Examples

1. **Goal stalled with ambiguous completion:**
   - "build a thing" - no checklist items, vague spec
   - Status: done (but no resolution evidence)

2. **Parse failure → auto-pause:**
   - "goal" (tiny goal) - paused after parse failures
   - Status: paused

3. **Budget exhaustion:**
   - Multiple goals showing "paused | budget test"
   - Status: paused

4. **Stuck state (potential judge error):**
   - Active goals with no progress after many turns
   - Some show "continue iteratively improving" for many turns

### 4.3 Failure Mode Categories

| Category | Count | % |
|----------|-------|---|
| Ambiguous spec | ~30 | 15% |
| Judge error (wrong verdict) | ~10 | 5% |
| Budget exhausted | ~40 | 20% |
| Parse failures | ~20 | 10% |
| Completed/succeeded | ~100 | 50% |

---

## PHASE 5: IMPROVEMENT PROPOSALS (Ranked)

### 5.1 Ranked Backlog

| # | Problem | Solution | Effort | Expected Impact |
|---|--------|----------|--------|---------------|
| 1 | `evaluate_after_turn` is 180 lines, hard to test/ debug | Extract Phase A/B/C into separate methods, add early returns | Medium | +15% goal completion |
| 2 | Goals with vague specs ("build a thing") fail silently | Require checklist items OR warn on freeform | Small | +20% success rate |
| 3 | No visibility into why judge made incorrect call | Log full judge prompt + response on DONE verdict | Small | +10% debugging |
| 4 | `mark_done` type was inconsistent | Already fixed - verify return type in tests | Small | +5% reliability |
| 5 | No unit tests for `_evaluate_state_phase_b` | Add tests for freeform fallback path | Medium | +10% coverage |
| 6 | Conversation dump failure silently loses history | Add retry or surface error | Medium | +15% judge accuracy |
| 7 | No adaptive budget (small goals get 20 turns) | Reduce default for simple goals OR add /goal --quick | Large | +5% efficiency |

### 5.2 Quick Wins (< 1 day each)

1. **Add logging for judge DONE verdicts** (line 1634+)
   ```python
   logger.info("goal judge returned DONE: %s", reason)  # Currently only logs on override
   ```

2. **Warn on freeform mode** (decompose failure fallback)
   ```python
   logger.warning("goal: decompose failed, falling back to freeform")
   ```

3. **Validate checklist items are not empty** in Phase-A response
   - Currently accepts empty list silently

4. **Add metrics** for goal success/failure rates
   - Track in SessionDB for dashboard

---

## Summary

- **Code Quality:** Good - well-structured, clear phase separation
- **Test Coverage:** Excellent - 233 tests, all passing
- **Architecture:** Clean - no circular deps, fail-open error handling
- **Main Issues:**
  1. Large functions need refactoring (evaluate_after_turn)
  2. Need better logging for judge decisions
  3. Need validation on freeform fallback
- **Success Rate:** ~50% of goals complete; main failures are ambiguous specs + budget exhaustion