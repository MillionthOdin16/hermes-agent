# Goal System Git History & Features Audit

## Repository Location
`/home/opc/.hermes/hermes-agent`

---

## Git History Summary

### Goals.py History (8 commits found)

| Commit | Date | Feature |
|--------|------|--------|
| `265bd59c1` | 2026-04-30 | Initial `/goal` implementation — persistent cross-turn goals (Ralph loop) |
| `404640a2b` | 2026-05-10 | `/goal checklist` + `/subgoal` user controls |
| `a63a2b7c7` | 2026-05-10 | Force judge to use tool calls instead of JSON-text |
| `307c85e5c` | 2026-05-?? | Auto-pause when judge returns unparseable output |
| `674fad148` | 2026-05-?? | Ctrl+C during /goal loop auto-pauses |
| `4a080b1d5` | 2026-05-10 | Forward standing goal state on session rotation |
| `3e7145e0b` | 2026-05-11 | **REVERTED** checklist + /subgoal feature stack |
| `486b692dd` | 2026-05-?? | Nous portal client tagging |

### Stashes (3 found)
```
stash@{0}: On main: hermes-update-autostash-20260512-155110
stash@{1}: On main: hermes-update-autostash-20260512-154249
stash@{2}: On main: hermes-update-autostash-20260512-010513
```
**Note:** Stashes do NOT contain goals.py modifications.

### Branches with Goal Changes
- `main` — contains all goal features
- `master` — legacy branch
- Several feature branches but no dedicated goal-only branches found

---

## Current Goal System Features (Active in goals.py)

### Core Architecture (3-Phase Judge System)

**Phase-A: Decompose**
- Lines 1066-1115: `decompose_goal()`
- Judge writes detailed checklist of completion criteria
- Minimum 5 items, biased toward MORE not fewer
- Falls back to freeform judge on failure

**Phase-B: Evaluate**
- Lines 1170-1335: `evaluate_checklist()`
- Judge evaluates EACH pending item against agent output
- read_file tool loop (max 5 calls) for conversation history
- Flip pending → completed | impossible
- Append new items discovered
- **Stickiness:** Terminal items frozen, only user can revert

**Phase-C: Plan Continuation**
- Lines 962-1018: `plan_continuation()`
- Lightweight LLM generates next-step instruction
- Max 300 tokens, 15s timeout
- Fail-open: falls back to template

### Command Interface

| Command | Handler | Description |
|---------|---------|------------|
| `/goal <text>` | GoalManager.set() | Set standing goal |
| `/goal` | GoalManager.status() | Show current state |
| `/goal status` | GoalManager.status() | Show current state |
| `/goal pause` | GoalManager.pause() | Pause continuation loop |
| `/goal resume` | GoalManager.resume() | Resume (resets turn counter) |
| `/goal clear` | clear_goal() | Drop the goal |
| `/subgoal add <item>` | GoalManager.subgoal_add() | Add checklist item |
| `/subgoal complete <n>` | GoalManager.subgoal_complete() | Mark item done |
| `/subgoal impossible <n>` | GoalManager.subgoal_impossible() | Mark item impossible |
| `/subgoal undo <n>` | GoalManager.subgoal_undo() | Revert terminal item |
| `/subgoal remove <n>` | GoalManager.subgoal_remove() | Delete item |
| `/subgoal clear` | GoalManager.subgoal_clear() | Clear all items |

### Persistence

- **Location:** SessionDB `state_meta` table
- **Key:** `goal:<session_id>`
- Survives session compression/rotation

### Robustness Features

| Feature | Default | Purpose |
|---------|---------|---------|
| `DEFAULT_MAX_TURNS` | 20 | Turn budget backstop |
| `DEFAULT_JUDGE_TIMEOUT` | 60s | Judge call timeout |
| `DEFAULT_MAX_CONSECUTIVE_PARSE_FAILURES` | 3 | Auto-pause guard |
| `DEFAULT_MAX_JUDGE_TOOL_CALLS` | 5 | Phase-B read_file cap |
| `_JUDGE_RESPONSE_SNIPPET_CHARS` | 4000 | Inline response size |

### Data Structures

**GoalState (lines 425-474)**
```python
@dataclass
class GoalState:
    goal: str
    status: str = "active"  # active | paused | done | cleared
    turns_used: int = 0
    max_turns: int = 20
    created_at: float
    last_turn_at: float
    last_verdict: Optional[str]
    last_reason: Optional[str]
    paused_reason: Optional[str]
    consecutive_parse_failures: int = 0
    checklist: List[ChecklistItem] = field(default_factory=list)
    decomposed: bool = False
```

**ChecklistItem (lines 386-422)**
```python
@dataclass
class ChecklistItem:
    text: str
    status: str = "pending"  # pending | completed | impossible
    added_by: str = "judge"   # judge | user
    added_at: float = 0.0
    completed_at: Optional[float] = None
    evidence: Optional[str] = None
```

### Constants

- `ITEM_PENDING = "pending"`
- `ITEM_COMPLETED = "completed"`
- `ITEM_IMPOSSIBLE = "impossible"`
- `GoalStatus`: ACTIVE, PAUSED, DONE, CLEARED
- `GoalVerdict`: INACTIVE, DECOMPOSE, CONTINUE, DONE, SKIPPED

---

## Reverted Features

### Commit `3e7145e0b` (2026-05-11)
Reverted the entire checklist stack:
- `/goal checklist` + `/subgoal` user controls
- Judge tool call enforcement
- Session rotation forward

**However:** Current codebase shows these features ARE present, suggesting they were re-implemented after revert.

---

## Audit Report Findings (GOAL_SYSTEM_AUDIT.md)

### Code Quality
- **Lines:** 1,924 in goals.py
- **Tests:** 233 tests across 7 files — all passing
- **Coverage:** Zero-coverage functions: NONE

### Main Issues Identified
1. `evaluate_after_turn` is 180 lines — needs refactoring
2. Goals with vague specs ("build a thing") fail silently
3. No visibility into WHY judge made incorrect call
4. `mark_done` return type was inconsistent (already fixed)
5. No unit tests for `_evaluate_state_phase_b` freeform fallback
6. Conversation dump failure silently loses history
7. No adaptive budget for simple goals

### Success Rate
- **~50%** of goals complete
- **Failure breakdown:**
  - 20% Budget exhaustion
  - 15% Ambiguous specs
  - 10% Parse failures
  - 5% Judge errors

### Quick Wins Proposed
1. Add logging for judge DONE verdicts
2. Warn on freeform mode fallback
3. Validate checklist items not empty
4. Add metrics for goal success/failure

---

## Files Examined

| File | Status | Notes |
|------|--------|-------|
| `hermes_cli/goals.py` | ✅ Active | 1,924 lines, full implementation |
| `tests/hermes_cli/test_goals.py` | ✅ Active | 233 tests |
| `cli.py` | ✅ Active | /goal command wiring |
| `gateway/run.py` | ✅ Active | Gateway goal handling |
| `run_agent.py` | ✅ Active | Agent integration |
| `GOAL_SYSTEM_AUDIT.md` | ✅ Current | Audit documentation |

---

## Summary

The goal system is a mature, production-ready feature with:

✅ **Active Features:**
- 3-phase judge system (decompose → evaluate → plan)
- Checklist mode with detailed completion criteria
- /goal + /subgoal command interface
- Judge tool calls (not JSON-text)
- Conversation dump for judge read_file
- Auto-pause after parse failures
- Stickiness for terminal items
- Session persistence

⚠️ **Known Issues:**
- Large functions need refactoring
- 50% success rate (main failures: budget exhaustion + ambiguous specs)
- Need better logging for judge decisions

📊 **Metrics:**
- 233 tests, all passing
- 1,924 lines of code
- ~50% goal completion rate