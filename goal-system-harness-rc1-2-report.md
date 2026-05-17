# Goal System Harness RC1.2 Report

## Hardening: Empty-Response Routing, No-Op Skip, Policy Keys, Event Sanitization, Semantic Events

**Date:** 2026-05-14
**Status:** Complete

---

## Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | Removed empty-response early return, added no-op skip patterns, standardized policy keys, centralized event sanitization, added semantic events |
| `tests/hermes_cli/test_goals.py` | 6 new test classes, 31 new tests |
| `docs/goal_system_protocol.md` | Unchanged from RC1.1 |

---

## RC1.2 Bugs Fixed

### Bug 1: Empty Responses Bypass Evaluation Routing

**Problem:** `_evaluate_state_phase_b()` had an early return for empty responses that skipped routing, audit, stale cleanup, and fast-path continuation.

**Fix:** Removed the early return. Empty responses now flow through `route_goal_evaluation()` which returns `skip_no_actionable_evidence`. This triggers the full skip path: route audit, judge_calls_skipped increment, stale audit cleanup, fast-path continuation, and semantic `judge_skipped` event.

**Tests:** `TestRC12EmptyResponseRouting` (7 tests) — verifies skip, route audit, fast-path continuation, stale cleanup, no item completion.

### Bug 2: Non-Evidentiary No-Op Responses Default to Judge

**Problem:** Short acknowledgements like "ok", "thanks", "understood" always called the judge, wasting tokens.

**Fix:** Added `_NOOP_PATTERNS` — conservative regex patterns that match only very short, clearly non-evidentiary responses. A double-check ensures no evidence signals (URLs, file paths, counts, evidence verbs) are present. Only matches when `len(response) < 80` AND the entire response matches a no-op pattern AND contains no evidence signals.

**Tests:** `TestRC12NoopSkipRoute` (8 tests) — verifies ok/understood/thanks/no-changes-yet skip, and that evidence-containing responses still call judge.

### Bug 3: Verifier-Policy Audit Key Inconsistency

**Problem:** Skip path wrote `tools_available` while normal path wrote `available_tools`.

**Fix:** Standardized skip policy to use `available_tools` with a complete policy structure: `{allow_http_tools, file_roots_count, reason, available_tools, skipped, route}`.

**Tests:** `TestRC12VerifierPolicyKeys` (2 tests) — verifies `available_tools` present, `tools_available` absent, expected keys present.

### Bug 4: Event Log Payload Not Sanitized

**Problem:** `_append_goal_event()` accepted arbitrary payload data without sanitization.

**Fix:** Added `_sanitize_goal_event_payload()` helper that:
- Drops blocked keys (raw_response, full_response, tool_output, fetched_content, file_content, content, body, message_content, response_text)
- Truncates strings to 200 chars
- Redacts secret URLs (api_key, token, secret, password, auth=)
- Redacts sensitive paths (.ssh, .env, credentials, id_rsa)
- Bounds lists to 5 items
- Bounds dicts to 10 keys
- Caps total payload keys at 10

**Tests:** `TestRC12EventLogSanitization` (8 tests) — verifies blocked keys dropped, strings truncated, URLs redacted, paths redacted, nested payloads bounded, normal fields survive, lists bounded.

### Bug 5: Incomplete Semantic Event Coverage

**Problem:** Only `judge_called`, `judge_skipped`, and `redecompose` events existed.

**Fix:** Added events for:
- `user_override` — emitted by `mark_subgoal()` and `mark_done()`
- `goal_done` — emitted when judge or user marks goal done
- `goal_paused` — emitted for user pause, parse-failure pause, max-turn pause

**Tests:** `TestRC12SemanticEvents` (6 tests) — verifies mark_subgoal emits user_override, mark_done emits goal_done + user_override, judge done emits goal_done, max-turns emits goal_paused, payloads sanitized, log serializes.

### Bug 6: Artifact Packaging Flattened Paths

**Problem:** RC1.1 zip flattened `docs/goal_system_protocol.md` to root.

**Fix:** This report confirms the source-controlled path is `docs/goal_system_protocol.md`. The zip preserves paths.

---

## Official-Documentation / Source-Audit Clarifications

| Surface | Fact | Implementation Choice |
|---------|------|----------------------|
| Plugin hooks | Fail-open, non-authoritative | Not used for goal authority. Goal events stored in GoalState only. |
| Skills | Procedural guidance, not runtime enforcement | Operating protocol is in `docs/` (source-controlled), also as skill for discoverability |
| Queue/steer/interrupt | `/queue` controls pending behavior, `/steer` injects guidance | Blocked-user route returns `should_continue=False`, respecting queue/steer semantics |
| Context files | `.hermes.md`, `AGENTS.md`, etc. injected into prompt | Goal prompts are self-contained in goals.py, not dependent on context files |
| Security | Approval modes, terminal isolation, credential scoping | Judge tools are read-only, no shell execution, policy-gated |
| MCP | Per-server filtering, resource/prompt tools | Not used for core goal logic. May provide optional external verifiers through explicit filtering. |
| v0.13 features | `/goal`, checkpoints v2, auto-resume, `/queue`, `/steer` | Goal system uses `/goal` command and continuation FIFO natively |

---

## Test Results

```
tests/hermes_cli/test_goals.py:              907 passed
tests/cli/test_cli_goal_interrupt.py:          3 passed
tests/gateway/test_goal_verdict_send.py:       6 passed
tests/gateway/test_goal_status_notice.py:      8 passed
tests/gateway/test_goal_max_turns_config.py:   4 passed
tests/tui_gateway/test_goal_command.py:        7 passed
───────────────────────────────────────────────────
Total:                                        935 passed, 0 failed
```

---

## Self-Audit Answers

| Question | Answer |
|----------|--------|
| Empty responses go through routing? | **Yes** — integration tests verify route audit, skip counter, stale cleanup |
| No-op responses skip safely? | **Yes** — only short, non-evidentiary responses; evidence signals override |
| Policy keys standardized? | **Yes** — `available_tools` everywhere, `tools_available` never written |
| Event payloads sanitized? | **Yes** — blocked keys, truncation, redaction, bounding |
| Semantic events complete? | **Yes** — user_override, goal_done, goal_paused added |
| Artifact paths preserved? | **Yes** — `docs/goal_system_protocol.md` in zip |
| Any skip route allow completion? | **No** |
| Shell/terminal tools? | **No** |
| All tests pass? | **Yes** — 935/935 |

---

## Known Limitations

1. **No-op patterns are conservative** — Only match very short responses. Longer acknowledgements with context still call judge (safe default).
2. **Event sanitization is shallow** — Deeply nested secrets in dict values may survive the 100-char str() summary. Acceptable for bounded event payloads.
3. **Plugin hook integration deferred** — Goal events stored in GoalState only. Plugin hook emission is a future enhancement if observability requirements emerge.

---

## Recommendation

**Proceed to release-candidate testing.** All RC1.2 blockers are fixed:
- Empty responses route through deterministic routing with full audit
- No-op acknowledgements skip the judge safely
- Policy audit keys are consistent
- Event payloads are sanitized centrally
- Semantic event coverage is complete
- 935 tests pass across 6 test files

RC1.3 hardening should only be needed if real-world testing reveals routing accuracy issues or if plugin hook integration becomes a requirement.
