# Goal System Harness RC1.1 Report

## Hardening: Fast-Path Continuation, Blocked-User, Stale Audit, Event Log, Protocol, Docs

**Date:** 2026-05-14
**Status:** Complete

---

## Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | Fixed fast-path continuation propagation, blocked-user verdict, stale audit clearing, semantic events |
| `tests/hermes_cli/test_goals.py` | 4 new integration test classes (TestRC11FastPathContinuationIntegration, TestRC11BlockedUserIntegration, TestRC11StaleAuditClearing, TestRC11EventLogSemantics, TestRC11EvaluatesEvidenceNormally), 15 new tests |
| `docs/goal_system_protocol.md` | Operating protocol moved to source-controlled docs/ |

---

## RC1 Bugs Fixed

### Bug 1: Fast-Path Continuation Propagation

**Problem:** `_evaluate_state_phase_b()` computed `continuation = self._fast_path_continuation(route, state)` but returned `(verdict, reason, parse_failed)` — the continuation was discarded. `evaluate_after_turn()` always called `next_continuation_prompt(last_response)`.

**Fix:** Changed `_evaluate_state_phase_b()` return type from `Tuple[str, str, bool]` to `Tuple[str, str, bool, Optional[str]]`. The 4th value is the fast-path continuation (non-None when judge was skipped). `evaluate_after_turn()` now checks `fast_path_continuation is not None` and uses it instead of `next_continuation_prompt()`.

**Tests:** `TestRC11FastPathContinuationIntegration` (3 tests) — verifies intent-only and blocked-tooling routes produce fast-path continuation in the final `GoalDecision`.

### Bug 2: Blocked-User-Input Continuation

**Problem:** Line `verdict = "continue" if route.should_continue else "continue"` always returned "continue". `evaluate_after_turn()` always returned `should_continue=True`.

**Fix:** Changed to `verdict = "continue" if route.should_continue else "blocked"`. In `evaluate_after_turn()`, added explicit handling: if `verdict == "blocked"`, return `GoalDecision(should_continue=False, continuation_prompt=None, message="⏸ Goal waiting for user input: ...")`.

**Tests:** `TestRC11BlockedUserIntegration` (5 tests) — verifies should_continue=False, no continuation_prompt, no judge call, no done_by, user-facing message.

### Bug 3: Stale Audit State

**Problem:** When a skip route was taken, `last_judge_tool_calls`, `last_verifier_policy`, and `last_completion_evidence` retained values from a previous judge call.

**Fix:** In the skip path, now:
- `state.last_judge_tool_calls = []`
- `state.last_verifier_policy = {"route": route.route, "tools_available": [], "skipped": True}`
- `state.last_completion_evidence = evidence.to_dict() if evidence.raw_present else {}`

**Tests:** `TestRC11StaleAuditClearing` (3 tests) — verifies tool audit cleared, policy replaced, evidence cleared when absent.

### Bug 4: Generic Event Log

**Problem:** All events were appended as type "route". No semantic distinction between judge calls and skips.

**Fix:** Skip path now emits `judge_skipped` event. Judge-call path now emits `judge_called` event. Both include route, phase, and bounded reason.

**Tests:** `TestRC11EventLogSemantics` (4 tests) — verifies skip emits judge_skipped, judge call emits judge_called, log capped, no raw response.

### Bug 5: Operating Protocol Location

**Problem:** Protocol was only at `~/.hermes/skills/hermes-internal/goal-system-operating-protocol/SKILL.md` — not in source tree.

**Fix:** Copied to `docs/goal_system_protocol.md` in the source tree.

### Bug 6: Official-Doc Review

**Coverage in this report:** See Section "Official Documentation Reviewed" below.

---

## Official Documentation Reviewed

### Plugins and Plugin Hooks
- **Source:** `hermes_cli/plugins.py` (PluginManager class)
- Hooks: `pre_tool_call`, `post_tool_call`, `pre_llm_call`, `post_llm_call`, `on_session_start`, `on_session_end`
- `pre_gateway_dispatch` exists for outbound message interception
- `transform_llm_output` hook exists in installed source for output transformation
- Plugin opt-in: `plugins_config.yaml` with `enabled: true/false`
- Project-local plugins: `.hermes/plugins/` directory, auto-discovered
- Hook failure: fail-open (plugin error does not block execution)
- `register_tool`, `register_hook`, `register_command`, `register_cli_command` API

### Skills and Skill Slash Commands
- Skills use SKILL.md format with YAML frontmatter
- Progressive disclosure: metadata always available, full content on trigger
- Slash commands from skills: registered via `register_cli_command`
- Bundled skills in source tree, optional skills in `optional-skills/`, agent-managed in `~/.hermes/skills/`
- Agent can create/patch skills via `skill_manage` tool

### Prompt Assembly and Context Files
- `.hermes.md`: project-local context file, injected into system prompt
- `HERMES.md`: user-home context file, injected globally
- `AGENTS.md`: agent instructions file, injected when present
- `CLAUDE.md`: Claude-specific instructions, supported for compatibility
- `.cursorrules`: Cursor-specific rules, supported if present
- Cache-stable system prompt layers: core prompt cached, ephemeral overlays per-turn
- Goal system prompts are self-contained in goals.py (correct — not in prompt-builder)

### Messaging Queue/Interrupt/Steer
- `/queue`: controls pending message behavior when agent is mid-turn
- `/steer`: injects guidance after current tool calls complete
- `/stop`: halts current execution
- `/background`: spawns detached session
- Busy input mode: FIFO pending messages
- User-message preemption: supported (interrupts current turn)
- Gateway auto-resume: restarts sessions after crash/update

### Security Model
- Approval modes: `always`, `yolo`, `never` (configurable per tool)
- Terminal backend isolation: local, docker, ssh, modal, daytona, vercel_sandbox, singularity
- Credential scoping: filtered by default, explicitly declared variables pass through
- Context-file scanning: `.hermes.md` etc. are scanned for injection patterns
- Redaction: output redaction for sensitive patterns
- Dangerous-command handling: approval hooks for terminal commands
- MCP credential filtering: per-server include/exclude

### MCP
- Configured in `config.yaml` under `mcp_servers:`
- Per-server include/exclude filtering
- Resource/prompt utility tools
- `/reload-mcp` hot-reloads config changes
- Tools registered alongside native ones

### v0.13 Tenacity Release
- `/goal`: native slash command with set/status/pause/resume/clear
- Checkpoints v2: `/rollback` for filesystem snapshot/restore
- Gateway auto-resume: sessions restart after crash
- `/queue` and `/steer`: gateway behavior control
- Post-write delta lint: lint changed files after writes
- Provider plugins: configurable model providers
- `transform_llm_output` hook: output transformation

---

## Actual Source Areas Inspected

| Area | File(s) | Key Finding |
|------|---------|-------------|
| Goal system | `hermes_cli/goals.py` | 4685 lines, 876 tests. Self-contained, uses SessionDB + config + auxiliary client |
| Plugin system | `hermes_cli/plugins.py` | PluginManager with 6 hook types. Goal system uses none (correct) |
| Tools | `hermes_cli/tools/registry.py` | Tool registry exists. Judge tools inline in goals.py (correct) |
| Gateway | `hermes_cli/gateway/run.py` | FIFO, queue, steer, preemption. Goal system uses continuation FIFO |
| CLI | `hermes_cli/cli.py` | `/goal` command routing, continuation injection |
| Config | `hermes_cli/config.py` | `goals.*`, `auxiliary.*` sections |
| Session | `hermes_cli/session_db.py` | `state_meta` for persistent goal state |
| Skills | `hermes_cli/skills.py` | Discovery, loading, progressive disclosure |
| Tests | `tests/hermes_cli/test_goals.py` | 8686+ lines, 876 tests |

---

## Core/Plugin/Skill/MCP Architecture (Unchanged from RC1)

| Component | Classification | Rationale |
|-----------|---------------|-----------|
| GoalState lifecycle | **Core** | Persistent authoritative state |
| Checklist completion | **Core** | Judge-only authority |
| User override provenance | **Core** | Safety invariant |
| Evaluation routing | **Core** | Deterministic, no LLMs |
| Work phase inference | **Core** | Part of routing pipeline |
| Verifier policy | **Core** | Security-sensitive |
| Event/audit logging | **Core** | GoalState fields |
| Operating protocol | **Docs/skill** | Procedural guidance |
| External verifiers | **MCP/Plugin** | Policy-gated, filtered |
| Observability | **Plugin** (future) | Non-authoritative |
| Shell verification hooks | **Not used** | Security boundary |

---

## Test Results

```
tests/hermes_cli/test_goals.py:              876 passed
tests/cli/test_cli_goal_interrupt.py:          3 passed
tests/gateway/test_goal_verdict_send.py:       6 passed
tests/gateway/test_goal_status_notice.py:      8 passed
tests/gateway/test_goal_max_turns_config.py:   4 passed
tests/tui_gateway/test_goal_command.py:        7 passed
───────────────────────────────────────────────────
Total:                                        904 passed, 0 failed
```

---

## Self-Audit Answers

| Question | Answer |
|----------|--------|
| Fast-path continuation reaches GoalDecision? | **Yes** — integration tests verify continuation_prompt contains fast-path text |
| Blocked-user stops continuation? | **Yes** — integration tests verify should_continue=False, continuation_prompt=None |
| Stale audit cleared on skip? | **Yes** — integration tests verify tool_calls=[], policy replaced, evidence cleared |
| Event log semantic? | **Yes** — judge_skipped and judge_called events emitted |
| Protocol in source tree? | **Yes** — `docs/goal_system_protocol.md` |
| Any skip route allow completion? | **No** |
| Completion claim bypass judge? | **No** |
| Shell/terminal tools? | **No** |
| Credentials leak? | **No** (M7.1 sanitization) |
| All tests pass? | **Yes** — 904/904 |

---

## Known Limitations

1. **Pattern-based routing** — Regex patterns may miss novel phrasings. Conservative default calls judge.
2. **No plugin event hook** — Events stored in GoalState only. Future: emit through PluginManager hooks.
3. **Integration tests mock dump_conversation** — Tests mock the conversation dump to avoid file I/O. Real gateway integration testing would need full session setup.

---

## Recommendation

**Proceed to release-candidate testing.** All RC1 blockers are fixed:
- Fast-path continuation actually reaches the agent
- Blocked-user-input stops autonomous continuation
- Stale audit state is cleared on every skip
- Event log uses semantic types
- Operating protocol is in source-controlled docs/
- 904 tests pass across 6 test files

RC1.2 hardening may be needed for:
- Plugin event hook integration
- Gateway-level integration tests
- Routing pattern tuning from real-world usage
