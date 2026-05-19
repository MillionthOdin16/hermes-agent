# Goal System Harness RC1 Report

## Official-Doc/Source Audit, Architecture Decision, Evaluation Routing, and Release-Candidate Robustness

**Date:** 2026-05-14
**Status:** Complete

---

## Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | Work phase constants, `infer_goal_work_phase`, `phase` field on `GoalEvaluationRoute`, phase wiring in `route_goal_evaluation` |
| `tests/hermes_cli/test_goals.py` | 3 new test classes (TestRC1WorkPhaseInference, TestRC1PhaseInRouting, TestRC1SelfAuditInvariants), 32 new tests |
| `~/.hermes/skills/hermes-internal/goal-system-operating-protocol/SKILL.md` | New skill: operating protocol for goal system development |

---

## 1. Official Documentation Reviewed

| Doc | Key Facts for Goal System |
|-----|---------------------------|
| `website/docs/reference/slash-commands.md` | `/goal` is a native slash command (core). Supports set/status/pause/resume/clear. `/queue` and `/steer` control gateway behavior. |
| `website/docs/reference/cli-commands.md` | CLI commands include goal management. Config via `config.yaml`. |
| `website/docs/user-guide/configuration.md` | `goals.max_turns` (default 20). `auxiliary.judge` configures judge model. Plugin config in `plugins_config.yaml`. |
| `website/docs/user-guide/sessions.md` | `SessionDB.state_meta` for persistent state. Checkpoints via `/rollback`. |
| `website/docs/reference/skills-catalog.md` | Skills use SKILL.md format. Progressive disclosure. Bundled + optional + agent-managed. |
| `SECURITY.md` | OS-level isolation is the true boundary. Credential scoping. Approval modes (yolo/always/never). Terminal backend isolation. |

**Implications:**
- `/goal` is core — not a plugin
- State persistence via `SessionDB.state_meta` (already used)
- Judge model configured at `auxiliary.judge` (already used)
- Plugin hooks exist but fail-open; goal system uses none (correct — core authority must not depend on plugin success)
- Skills are procedural guidance, not authoritative logic (correct place for operating protocol)

---

## 2. Actual Source Areas Inspected

| Area | File(s) | Findings |
|------|---------|----------|
| Core goal system | `hermes_cli/goals.py` (~4650 lines) | GoalState, GoalManager, evaluate_after_turn, evaluate_checklist, next_continuation_prompt, persistence via SessionDB |
| Plugin system | `hermes_cli/plugins.py` | PluginManager with register_tool/register_hook/register_command. Hooks: pre_tool_call, post_tool_call, pre_llm_call, post_llm_call, on_session_start, on_session_end. Fail-open behavior. |
| Tools architecture | `hermes_cli/tools/registry.py`, `model_tools.py` | Tool registry exists. Judge tools are inline in goals.py (correct — they're goal-specific, not general tools). |
| Gateway | `hermes_cli/gateway/run.py` | Command handling, busy input mode, FIFO/pending messages, post-delivery callbacks, user-message preemption. |
| CLI integration | `hermes_cli/cli.py` | `/goal` command routing, continuation prompt injection, pending input queue. |
| Config | `hermes_cli/config.py` | `goals.*` config section. `auxiliary.*` for judge/planner models. |
| Session | `hermes_cli/session_db.py` | SessionDB with state_meta. Goal state persists via get_meta/set_meta. |
| Tests | `tests/hermes_cli/test_goals.py` (8470+ lines) | 861 tests. Coverage for all milestones M1-M8. |

**Harness capabilities used by goal system:**
- SessionDB for persistence
- Config for max_turns, judge model
- Auxiliary client for judge/planner LLM calls

**Capabilities intentionally NOT used:**
- Plugin hooks (core authority must not depend on plugin success)
- Tool registry (judge tools are goal-specific inline tools)
- Event bus (no safe existing seam found; audit fields sufficient)
- Prompt-builder internals (goal prompts are self-contained)

---

## 3. Architecture Decision Table

| Component | Classification | Rationale |
|-----------|---------------|-----------|
| GoalState lifecycle | **Core** | Persistent state must be authoritative |
| Checklist completion authority | **Core** | Only the judge completes items |
| User override provenance | **Core** | `resolved_by="user"` is a safety invariant |
| Re-decomposition | **Core** | Safe merge with preserved progress |
| Judge evaluation | **Core** | Completion authority |
| Continuation scheduling | **Core** | Tightly coupled to evaluation |
| Evaluation routing | **Core** | Deterministic, no LLMs, part of evaluation pipeline |
| Work phase inference | **Core** | Deterministic, part of routing |
| Verifier policy | **Core** | Security-sensitive, must be authoritative |
| Event/audit logging | **Core** | GoalState fields, not plugin events |
| Goal status rendering | **Core** | /goal command output |
| Project-specific goal protocols | **Skill** | Procedural guidance, not authority |
| External verifier integrations | **MCP/Plugin** | Optional, policy-gated, filtered |
| Observability/export | **Plugin** (future) | Non-authoritative observation |
| Pre-LLM contextual reminders | **Not used** | Goal prompts are self-contained |
| Shell hooks for verification | **Not used** | Security boundary violation |

---

## 4. Operating Protocol Surface

Created as a **skill** at `~/.hermes/skills/hermes-internal/goal-system-operating-protocol/SKILL.md`.

**Rationale:** Skills are the correct Hermes-native surface for procedural guidance. The protocol defines authority boundaries, safety constraints, evidence requirements, and development workflow. It is not authoritative logic — it teaches how to work with the goal system.

**Contents:**
- Authority boundaries (judge, user override, evidence as claims)
- Safety constraints (no shell tools, policy-gated verification, redaction)
- Evaluation routing and work phase definitions
- Evidence requirements for completion
- Development workflow (explore → plan → implement → verify → review → self-audit → package)
- Core/plugin/skill/MCP classification

---

## 5. Work Phase/Mode Behavior

### New Constants (goals.py)

```
PHASE_EXPLORE = "explore"
PHASE_PLAN = "plan"
PHASE_IMPLEMENT = "implement"
PHASE_VERIFY = "verify"
PHASE_REVIEW = "review"
PHASE_BLOCKED = "blocked"
PHASE_DONE = "done"
```

### `infer_goal_work_phase(state, last_response, evidence=None)`

**Location:** goals.py:280

**Deterministic, no LLMs.** Returns one of the PHASE_* constants.

**Logic (priority order):**
1. Goal inactive or all items terminal → `done`
2. Empty response → `explore`
3. Blocked-user patterns → `blocked`
4. Blocked-tooling patterns → `blocked`
5. Structured finality evidence → `review`
6. Verify/test patterns → `verify`
7. Evidence verbs → `implement`
8. Inspection/research patterns (2+ hits) → `explore`
9. Intent/planning patterns → `plan`
10. URLs/file paths without verbs → `explore`
11. Conservative default → `explore`

### Phase in GoalEvaluationRoute

Added `phase: str = ""` field. Populated by `route_goal_evaluation()` via `infer_goal_work_phase()`. Included in `to_dict()` only when non-empty (backward compatible).

---

## 6. Routing Behavior

Unchanged from M8 except:
- `phase` field now populated on all route returns
- `PHASE_BLOCKED` used explicitly for blocked routes
- `PHASE_DONE` used explicitly for inactive routes

---

## 7. Audit Fields

Unchanged from M8:
- `last_evaluation_route: Dict[str, Any]` — now includes `phase` when non-empty
- `judge_calls_made: int`
- `judge_calls_skipped: int`
- `goal_event_log: List[Dict[str, Any]]` — capped at 50

---

## 8. Fast-Path Continuation

Unchanged from M8:
- `skip_intent_only` → steer toward concrete action
- `skip_no_actionable_evidence` → ask for next step
- `skip_blocked_user_input` → None (stop autonomous loop)
- `skip_blocked_tooling` → ask for missing access/tool

---

## 9. Self-Audit Invariant Test Class

### `TestRC1SelfAuditInvariants` (15 tests)

Tests that verify goal-system invariants hold:
- No shell/terminal/run_command judge tools
- Decomposition JSON contract unchanged (ChecklistItem fields)
- Parsed evidence does not auto-complete items
- Verifier candidates do not auto-enable tools
- HTTP tools disabled by default
- File tools disabled without roots
- Route skip cannot set done_by
- User override actor is "user"
- Prompt safety guidance present
- Candidates are claims, not proof
- Route audit no raw response
- Tool audit no fetched content
- Sensitive paths redacted
- Secret URLs redacted
- Phase constants defined

---

## 10. Test Results

```
tests/hermes_cli/test_goals.py:              861 passed
tests/cli/test_cli_goal_interrupt.py:          3 passed
tests/gateway/test_goal_verdict_send.py:       6 passed
tests/gateway/test_goal_status_notice.py:      8 passed
tests/gateway/test_goal_max_turns_config.py:   4 passed
tests/tui_gateway/test_goal_command.py:        7 passed
───────────────────────────────────────────────────
Total:                                        889 passed, 0 failed
```

---

## 11. Self-Audit Answers

| Question | Answer |
|----------|--------|
| What official Hermes docs were reviewed? | slash-commands.md, cli-commands.md, configuration.md, sessions.md, skills-catalog.md, SECURITY.md |
| What actual Hermes source areas were inspected? | goals.py, plugins.py, registry.py, gateway/run.py, cli.py, config.py, session_db.py |
| What current Hermes features affect architecture? | Plugin hooks (fail-open), SessionDB persistence, auxiliary judge config, /queue and /steer |
| What should stay core? | GoalState, checklist authority, user override, re-decomposition, judge, routing, verifier policy, audit |
| What should be plugin/hook? | Optional observation/events (future), external verifier integrations |
| What should be skill/context file? | Operating protocol, project-specific workflows |
| What should be MCP? | External verifier tool surfaces only, through explicit filtering |
| What should intentionally not be used? | Shell hooks for verification, prompt-builder internals for goal rules |
| Did any skip route allow completion? | No |
| Can completion claim bypass judge? | No |
| Can structured evidence auto-complete? | No |
| Can verifier candidates auto-call tools? | No |
| Can judge tools run shell/terminal? | No |
| Can HTTP/file tools be exposed outside policy? | No |
| Can credentials leak into prompts? | No (M7.1 sanitization) |
| Can stale audits misrepresent? | No (event log append-only, skip routes don't touch feedback) |
| Did all tests pass? | Yes — 889/889 |
| Is RC testing appropriate? | Yes |

---

## 12. Confirmations

- ✅ No auto-completion from parsed evidence
- ✅ No auto-verification (tools only in judge loop)
- ✅ No shell/terminal/run_command tools
- ✅ No decomposition JSON contract change
- ✅ No verification_steps added
- ✅ No broad CLI/gateway rewrite
- ✅ All prior behavior preserved (M1-M8)

---

## 13. Known Limitations

1. **Pattern-based phase inference** — Explore/plan/verify phases use regex patterns. Complex semantic phrasings may mis-classify. Conservative default is `explore`.
2. **No plugin event seam yet** — Goal events are stored in GoalState.audit fields. A future plugin hook integration could emit non-authoritative events for observability.
3. **Operating protocol is a skill** — Not enforced at runtime. It's guidance for developers, not a runtime constraint. The actual enforcement is in code (tests, routing, policy).

---

## 14. Recommendation

**Proceed to release-candidate testing.** The goal system has:
- Complete milestone chain (M1-M8 + RC1)
- 889 passing tests across 6 test files
- Deterministic evaluation routing with work phase labels
- Self-audit invariant test class for ongoing verification
- Operating protocol skill for development guidance
- Architecture decision documented with clear core/plugin/skill/MCP boundaries

RC1.1 hardening may be needed for:
- Plugin event hook integration (if observability requirements emerge)
- Routing pattern tuning based on real-world usage
- Work phase accuracy improvements
