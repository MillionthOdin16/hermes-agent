# Goal System Milestone 7.1 Report

## Prompt-Safety Hardening

**Date:** 2026-05-14
**Status:** Complete

---

## Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | 4 new functions, 2 updated functions, 1 new constant list |
| `tests/hermes_cli/test_goals.py` | 7 new test classes, 24 new tests |

---

## 1. Finality Line Dedup (Section 1)

**Problem:** When `evidence.declares_completion` is true, `_evidence_summary_for_judge()` appended "EXPLICIT FINALITY CLAIM: agent claims all work is complete" AND the `checklist_items_addressed` list contained finality-language items like "all checklist items are complete", causing the judge to see the same concept twice.

**Fix:** Filter out items from `checklist_items_addressed` that match `_EVIDENCE_FINALITY_PATTERNS` when `declares_completion` is true. Non-finality items are preserved.

**Behavior:**
- `EXPLICIT FINALITY CLAIM` appears exactly once when `declares_completion` is true
- `Items addressed` line excludes finality-language items when finality is already declared
- When `declares_completion` is false, all items are preserved unchanged

---

## 2. URL Sanitization in Parsed Evidence Summary (Section 2)

**Problem:** `_evidence_summary_for_judge()` rendered raw `evidence.urls` directly, leaking credentials (user:pass) and secret query parameters (api_key, token, secret, password, auth).

**Fix:** URLs in the evidence summary are now sanitized via `_redact_credentialed_url()`:
- URLs with userinfo: rendered as `https://***@hostname/path`
- URLs with secret query parameters: omitted entirely (returned as None)
- Safe URLs: preserved unchanged

**Also applied to:** `evidence.artifacts` field via `_sanitize_mixed_url_list()`

---

## 3. Consistent URL Sanitization Across All Judge-Facing Surfaces (Section 3)

**Surfaces sanitized:**
1. `_evidence_summary_for_judge()` — URLs and artifacts fields
2. `_verifier_candidates_summary_for_judge()` — artifacts candidates
3. `state.last_completion_evidence` — URLs and artifacts stored on GoalState

**Implementation:**
- `_redact_credentialed_url()` — reused from M7 for URL sanitization
- `_sanitize_mixed_url_list()` — new helper for artifact strings containing comma-separated URLs
- `last_completion_evidence` sanitizes URLs before persisting to avoid storing secrets on disk

**Audit entries:** HTTP audit continues to store hostname only (already implemented in M5.2).

---

## 4. Sensitive File Path Sanitization (Section 4)

**Problem:** `_evidence_summary_for_judge()` could render sensitive paths like `.ssh`, `.env`, credentials files.

**Fix:** Added `_sanitize_sensitive_paths()` with patterns for:
- `.ssh/` paths
- `.env` and `.env.*` files
- `credentials.json`, `secrets.json`, `apikey.*`, `api_key.*`
- `.netrc`, `.pgpass`, `.npmrc`, `.pypirc`

**Behavior:**
- Sensitive paths replaced with `[redacted sensitive path]`
- Normal paths preserved unchanged
- Applied to both `evidence.files` and `evidence.artifacts` in judge prompt
- Applied to `last_completion_evidence` storage

---

## 5. Judge Usefulness Preserved (Section 5)

- Normal URLs like `https://example.com/report` still appear
- Normal files like `outputs/result.csv` still appear
- Counts/reconciliations still appear
- Known gaps/blockers/exclusions/remaining work still appear
- Parsed evidence remains claims, not proof
- Verifier candidates remain claims, not proof

---

## 6. Prior Behavior Preserved (Section 6)

All 781 tests pass. No regressions in:
- ChecklistItem.item_id stability
- Deterministic legacy item ID backfill
- ChecklistItem.resolved_by
- GoalState.done_by, last_judge_feedback
- Judge pending_reasons
- Feedback-shaped continuation
- Phase C planner feedback context
- Structured COMPLETION EVIDENCE instruction
- Stale feedback cleanup
- User override actor semantics
- Multi-facet classification
- Regex classifier precision
- Modular decomposition invariant blocks
- Safe re-decomposition (M3.1)
- Verifier policy/audit (M5.2)
- Evidence parsing hardening (M6.2)
- M7 candidate summary behavior
- Old GoalState JSON compatibility
- /goal and /subgoal behavior

---

## 7. Tests Added/Updated

| Test Class | Tests | Covers |
|-----------|-------|--------|
| TestM71FinalityDedup | 4 | Single finality line, filtered items, items kept when no finality, template has no finality |
| TestM71EvidenceUrlSanitization | 6 | userinfo redaction, api_key omission, token omission, password omission, safe URL preservation, no raw credentials |
| TestM71ArtifactUrlSanitization | 4 | userinfo redaction, api_key omission, safe paths preserved, consistency between evidence and candidate summaries |
| TestM71StoredEvidenceSanitization | 2 | URLs sanitized in stored evidence, artifacts sanitized in stored evidence |
| TestM71SensitivePathSanitization | 6 | .ssh redacted, .env redacted, .env.* redacted, credentials.json redacted, normal paths preserved, evidence summary redacts |
| TestM71NoForbiddenAdditions | 2 | No shell tools, no verification_steps field |

**Total new tests:** 24

---

## 8. Full Test Results

```
tests/hermes_cli/test_goals.py:              753 passed
tests/cli/test_cli_goal_interrupt.py:          3 passed
tests/gateway/test_goal_verdict_send.py:       6 passed
tests/gateway/test_goal_status_notice.py:      8 passed
tests/gateway/test_goal_max_turns_config.py:   4 passed
tests/tui_gateway/test_goal_command.py:        7 passed
───────────────────────────────────────────────────
Total:                                        781 passed, 0 failed
```

---

## 9. Known Limitations

1. **Credential redaction** uses keyword scanning for query parameters (api_key, token, secret, password, auth). Non-standard secret parameter names may not be caught.
2. **Sensitive path patterns** are regex-based and may miss novel sensitive file names. The pattern list is conservative.
3. **Comma-separated URLs** in artifact strings are split on `", "` (comma+space). URLs separated by bare commas may not be individually sanitized.
4. **Parser file detection** — the `_FILE_PATH_RE` regex in the parser may not detect all valid file paths (e.g., `.ssh/id_rsa` without extension). This is a parser limitation, not a sanitization issue.

---

## 10. Recommendation for Milestone 8

Milestone 8 should focus on:
1. **Verification step auto-population** — optionally pre-fill verification_steps in decomposition based on parsed evidence candidates, gated behind an explicit opt-in flag.
2. **Judge feedback loop improvements** — use verifier tool outputs to enrich pending_reasons with specific failure details.
3. **Evidence quality scoring** — rate the strength of parsed evidence to help the judge prioritize verification efforts.
