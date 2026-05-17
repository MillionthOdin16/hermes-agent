# Goal System Loop Guard Sanitization Apply Report

**Date:** 2026-05-14
**Patch:** loop_guard_sanitization_patch.patch (from user-provided zip)

---

## 1. Patch Application Method

The patch required **manual adaptation**. `git apply` failed with context conflicts because the files had already been modified by prior loop-guard audit patches. All changes from the patch were applied by hand following the patch's exact intent. No behavior was changed beyond the patch's scope.

## 2. Files Changed

- `hermes_cli/goals.py` — sanitization helper, sensitive path patterns, URL redaction, loop guard verdict/message, evidence persistence
- `tests/hermes_cli/test_goals.py` — sanitization tests, stalled message tests

## 3. Centralized Safe Evidence Persistence Helper

Added `_completion_evidence_to_safe_dict(evidence)` at line 2541. This helper:
- Calls `evidence.to_dict()` then sanitizes all list fields
- Uses `_sanitize_evidence_string_list()` for each field (checklist_items_addressed, artifacts, files, verification_performed, counts_or_reconciliations, known_gaps, blockers, exclusions, remaining_work, parse_warnings)
- URLs field uses `is_url_field=True` to redact credentialed URLs via `_redact_credentialed_url()`
- Non-URL fields get `_sanitize_event_string()` + `_sanitize_sensitive_paths()`
- Strips unknown keys (raw response, tool output, fetched content, etc.)
- Returns `{}` for None or non-present evidence

## 4. All last_completion_evidence Assignment Paths

| Line | Path | Uses safe helper? |
|------|------|-------------------|
| 1342 | `from_json` deserialization | N/A (read path, not a write) |
| 3996 | Normal judge path (`evaluate_checklist`) | ✓ `_completion_evidence_to_safe_dict(evidence)` |
| 4780 | Skipped-route path | ✓ `_completion_evidence_to_safe_dict(evidence)` |
| 4821 | Loop-guard path | ✓ `_completion_evidence_to_safe_dict(evidence)` |

**No raw `evidence.to_dict()` assignments to `state.last_completion_evidence` exist anywhere in the code.**

## 5. Credentialed URL Redaction

`_redact_credentialed_url()` (line 2365) redacts:
- URLs with `user:pass@` userinfo → redacted to `user:***@`
- URLs with query params containing: `api_key`, `apikey`, `token`, `secret`, `password`, `auth`, `credential`
- Returns `None` (omitted) for fully credentialed URLs

## 6. Sensitive Path Redaction

`_SENSITIVE_PATH_PATTERNS` (line 2490) redacts paths matching:
- `.ssh/`, `.ssh.`, `.ssh` at boundary
- `.env`, `.env.` at boundary
- `credentials/`, `secrets/` directories
- `credentials.json`, `secrets.yaml`, etc.
- `id_rsa` at boundary
- `.netrc`, `.pgpass`, `.npmrc`, `.pypirc`

Matching paths are replaced with `[redacted sensitive path]`.

## 7. Loop Guard Message: "Goal stalled"

Loop guard returns verdict `"stalled"` (line 4832) with message `"⏸ Goal stalled: {reason}"` (line 4579).

The loop guard reason says: "Goal stalled: the same evidence has been evaluated repeatedly without checklist progress."

## 8. Blocked-User Message: "waiting for user input"

Blocked-user returns verdict `"blocked"` (line 4589) with message `"⏸ Goal waiting for user input: {reason}"` (line 4593).

These are separate code paths with distinct messages. The loop guard does NOT say "waiting for user input."

## 9. Targeted Test Results

`TestLoopGuardSanitizationPatch` (4 tests):
- `test_completion_evidence_safe_dict_sanitizes_urls_and_paths` — PASS
- `test_evaluate_checklist_stores_sanitized_evidence` — PASS
- `test_loop_guard_stores_sanitized_evidence_and_message_is_stalled` — PASS
- `test_blocked_user_message_still_waits_for_input` — PASS

`TestLoopGuardAuditSemantics` (7 tests): all PASS
`TestPhaseBIntegration` (6 tests): all PASS

**Targeted total: 17 passed**

## 10. Full Goal-System Test Results

```
tests/hermes_cli/test_goals.py:              978 passed
tests/cli/test_cli_goal_interrupt.py:          7 passed
tests/gateway/test_goal_verdict_send.py:       5 passed
tests/gateway/test_goal_status_notice.py:      4 passed
tests/gateway/test_goal_max_turns_config.py:   1 passed
tests/tui_gateway/test_goal_command.py:       11 passed
───────────────────────────────────────────────────
Total:                                       1010 passed, 0 failed
```

## 11. Completion Authority

Completion authority remains judge/user only. The loop guard does NOT mark items complete, does NOT set done_by, and returns should_continue=False with the goal staying ACTIVE.

## 12. No Shell/Terminal Judge Tool

No shell, terminal, run_command, bash, or exec judge tool was added. The existing tool set remains: read_file, http_status, http_get_text, file_exists, count_lines, read_text_file.

## 13. Known Limitations

1. `_sanitize_event_string` truncates but doesn't deep-scan prose for embedded credentialed URLs
2. `_SENSITIVE_PATH_PATTERNS` is not exhaustive
3. Loop guard threshold (3 consecutive) is hardcoded

## 14. Recommendation

**Continue real use.** The sanitization patch is applied, all evidence persistence paths use the centralized safe helper, loop guard says "stalled" not "waiting for user input", and 1010/1010 tests pass.
