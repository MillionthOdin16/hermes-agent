# Goal System Harness RC1.3 Report

## Event Sanitization Hardening and Blocked-Route Precedence Fix

**Date:** 2026-05-14
**Status:** Complete

---

## Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | Recursive case-insensitive event sanitization; blocked-pattern checks moved before URL/file/count checks |
| `tests/hermes_cli/test_goals.py` | 2 new test classes, 22 new tests |

---

## RC1.3 Fixes

### Fix 1: Recursive, Case-Insensitive Event Payload Sanitization

**Problem:** `_sanitize_goal_event_payload()` was shallow — it dropped blocked top-level keys and sanitized top-level strings, but list items and nested dict values could still contain secret URLs, sensitive paths, or raw-response-like values. Blocked keys were case-sensitive (so `Raw_Response` or `toolOutput` survived).

**Fix:** Complete rewrite of the sanitization system:

- **`_is_blocked_key(key)`** — case-insensitive blocked key check. Normalizes keys to lowercase and strips underscores before matching. Catches `raw_response`, `Raw_Response`, `RAW_RESPONSE`, `rawresponse`, `toolOutput`, `tool_output`, etc.

- **`_sanitize_event_string(value)`** — truncates to 200 chars, redacts secret URLs (api_key, apikey, token, secret, password, auth=, credential), redacts userinfo in URLs, redacts sensitive paths (.ssh, .env, credentials, secrets, id_rsa, .netrc, .npmrc, .pypirc — both absolute and relative forms).

- **`_sanitize_goal_event_payload(data, _depth=0)`** — recursive. Drops blocked keys at any nested level. Sanitizes strings at any nested level. Recurses into dicts (up to `_MAX_EVENT_DEPTH=3`). Calls `_sanitize_event_list` for lists. Caps at 10 keys per dict.

- **`_sanitize_event_list(items, _depth)`** — recursively sanitizes list items (strings, dicts, nested lists). Bounds to 5 items + summary marker.

- **`_SENSITIVE_PATH_MARKERS`** — expanded to include relative forms: `.ssh/`, `.env`, `credentials`, `secrets`, `id_rsa`, `.netrc`, `.npmrc`, `.pypirc` (with and without leading `/`).

**Tests:** `TestRC13RecursiveEventSanitization` (14 tests) — verifies case-insensitive blocked key matching, nested dict sanitization, list item redaction, relative path redaction, deep nesting summarization, normal field preservation, event log cap.

### Fix 2: Blocked-Route Precedence for URL/File Messages

**Problem:** URL/file/count checks happened before blocked-pattern checks in `route_goal_evaluation()`. So "I cannot access https://example.com without credentials" would match the URL check and call the judge, when it should route as blocked.

**Fix:** Moved blocked-pattern checks (both `_BLOCKED_USER_PATTERNS` and `_BLOCKED_TOOLING_PATTERNS`) to BEFORE the URL/file/count checks. The routing priority is now:

1. Structured evidence → call_judge (highest)
2. Verifier candidates → call_judge
3. Completion claims → call_judge
4. Evidence verbs → call_judge
5. **Blocked patterns → skip** (moved UP)
6. URL/file/count checks → call_judge
7. Intent-only → skip
8. Conservative default → call_judge

This ensures that responses like "I cannot access https://..." route as blocked, while "I verified https://..." (which contains evidence verb "verified") still calls the judge because evidence verbs are checked first.

**Tests:** `TestRC13BlockedRoutePrecedence` (8 tests) — verifies blocked URL/file messages skip, verified URLs call judge, structured evidence with URLs calls judge, blocked routes don't complete items or set done_by, blocked routes clear stale audit.

---

## Test Results

```
tests/hermes_cli/test_goals.py:              929 passed
tests/cli/test_cli_goal_interrupt.py:          3 passed
tests/gateway/test_goal_verdict_send.py:       6 passed
tests/gateway/test_goal_status_notice.py:      8 passed
tests/gateway/test_goal_max_turns_config.py:   4 passed
tests/tui_gateway/test_goal_command.py:        7 passed
───────────────────────────────────────────────────
Total:                                        957 passed, 0 failed
```

---

## Self-Audit Answers

| Question | Answer |
|----------|--------|
| Blocked keys matched case-insensitively? | **Yes** — `Raw_Response`, `toolOutput`, `RAW_RESPONSE` all blocked |
| Nested values sanitized recursively? | **Yes** — dicts, lists, strings sanitized at any depth up to 3 |
| Secret URLs redacted at nested levels? | **Yes** — `api_key`, `token`, `secret`, `password`, `auth=`, `credential` |
| Sensitive paths redacted (relative + absolute)? | **Yes** — `.env`, `.ssh/id_rsa`, `/credentials`, etc. |
| Blocked URL messages skip judge? | **Yes** — "I cannot access https://..." routes as blocked |
| Verified URL messages still call judge? | **Yes** — evidence verbs take priority over blocked patterns |
| No prior behavior regressed? | **Yes** — 957/957 tests pass |
| Shell/terminal tools? | **No** |
| All RC1.2 behavior preserved? | **Yes** — empty routing, no-op skip, policy keys, semantic events all intact |

---

## Known Limitations

1. **Secret URL detection is keyword-based** — URLs with non-standard secret parameter names (e.g., `?my_custom_auth=...`) may not be redacted. Conservative: the event payload itself is bounded and non-authoritative.
2. **Max recursion depth of 3** — Deeper nesting is summarized, not fully sanitized. Acceptable for bounded event payloads that should not exceed this depth in practice.
3. **Blocked patterns still regex-based** — Novel phrasings of "cannot proceed" may not match. Conservative default calls judge.

---

## Recommendation

**Proceed to release-candidate testing.** All RC1.3 fixes are narrow and well-tested. The event sanitization is now recursive and case-insensitive. Blocked-route precedence correctly handles URL/file messages that indicate inability to proceed. 957 tests pass across 6 test files.

No further hardening milestones are needed before RC testing. Real-world usage should drive any additional pattern tuning or plugin hook integration.
