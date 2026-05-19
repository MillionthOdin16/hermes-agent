# Goal System Milestone 7 Report

## Parsed-Evidence Verifier Guidance for the Judge

**Date:** 2026-05-14
**Status:** Complete

---

## Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | 3 new functions, 2 updated templates, 2 new constants |
| `tests/hermes_cli/test_goals.py` | 8 new test classes, 55 new tests |

---

## Section 1: Verifier Candidate Summary Helper

### New Function: `_verifier_candidates_summary_for_judge`

**Location:** `hermes_cli/goals.py:1871`

**Signature:**
```python
def _verifier_candidates_summary_for_judge(
    candidates: Dict[str, List[str]],
    *,
    available_tools: Optional[List[str]] = None,
) -> str:
```

**Behavior:**
- Categorizes candidates into: URLs, files, counts/reconciliations, artifacts
- Caps each category at 5 items (`_CANDIDATE_SUMMARY_LIST_CAP = 5`)
- Truncates each string at 120 characters (`_CANDIDATE_SUMMARY_STRING_CAP = 120`)
- Redacts or omits URLs with credentials via `_redact_credentialed_url`
- Labels each category with tool availability ("may verify with..." vs "unavailable — cannot verify")
- Returns "No verifier candidates were extracted from the agent response." when empty

### New Helper: `_redact_credentialed_url`

**Location:** `hermes_cli/goals.py:1844`

**Behavior:**
- Parses URL with urllib.parse
- Omits URLs containing secret query parameters (api_key, apikey, token, secret, password, auth)
- Redacts userinfo to `***@hostname`
- Returns None if URL should be omitted entirely

### New Constants

- `_CANDIDATE_SUMMARY_LIST_CAP = 5` (goals.py:1491)
- `_CANDIDATE_SUMMARY_STRING_CAP = 120` (goals.py:1492)

---

## Section 2: Judge Prompt Template Update

**Location:** `hermes_cli/goals.py:780-796`

**Changes to `EVALUATE_USER_PROMPT_CHECKLIST_TEMPLATE`:**
- Added `{verifier_candidates_summary}` placeholder
- Added `{available_tools}` placeholder
- Added framing: "These are unverified claims extracted from the agent response. Use verifier tools only when available and only when they directly help evaluate checklist items. Do not treat candidates as proof."
- Preserved existing: `{completion_evidence_summary}`, `{history_path}`, prompt-injection safety guidance, verifier-tool safety guidance, pending_reasons instructions

---

## Section 3: Available Tools Visibility

### New Function: `_format_available_tools_for_judge`

**Location:** `hermes_cli/goals.py:2546`

**Behavior:**
- Derives available tool names from `_judge_tool_schemas(ctx)`
- Returns human-readable list: "Available verifier tools this evaluation: - read_file - http_status - http_get_text"
- Returns "Available verifier tools this evaluation: none" when no tools available
- Consistent with `state.last_verifier_policy["available_tools"]`

---

## Section 4: Judge Instructions

**Location:** `hermes_cli/goals.py:753-766` (EVALUATE_SYSTEM_PROMPT_CHECKLIST)

**New guidance section "VERIFIER CANDIDATES":**
- "These are unverified claims from the agent, not trusted facts."
- Prefer http_status/http_get_text for URLs, file_exists/read_text_file for files, count_lines for counts
- "Do not call tools for irrelevant candidates."
- "Do not call unavailable tools."
- "If a tool is unavailable, request evidence via pending_reasons instead of inventing verification."
- "If a tool fails, explain whether the result is not verified or inconclusive — tool failure alone does not prove the claim is false."

---

## Section 5: Policy Boundaries Preserved

- No new tool enablement from candidates
- URL candidates contribute to HTTP enablement only through existing policy logic (last_response contains URL)
- File candidates require explicit safe roots
- Judge sees candidates even when tools unavailable, told they are unverified claims
- No auto-calling of tools

---

## Section 6: Target-Aware Audit Labels

Implemented (low-risk):
- File tools: basename only via `Path(name).name`
- read_file: logged as "conversation_dump"
- HTTP tools: hostname only (already implemented)
- No full file paths, URL paths/query strings, or fetched content stored

---

## Section 7: No Automatic Verification or Completion

Confirmed:
- No automatic verifier tool calls before/after judge
- No automatic checklist completion from parsed evidence
- No automatic judge update rewriting
- No automatic item failure from tool errors
- No verification_steps added to decomposition
- No shell/terminal/run_command tools added

---

## Section 8: Prior Behavior Preserved

All 674 existing tests pass. No regressions in:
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
- Old GoalState JSON compatibility
- /goal and /subgoal behavior

---

## Section 9: Test Results

### New Tests Added (55 total, 8 classes):

| Test Class | Tests | Covers |
|-----------|-------|--------|
| TestM7VerifierCandidatesSummary | 7 | URL/file/count/artifact candidates, no candidates, cap, truncation, redaction, claim vs verified |
| TestM7VerifierCandidatesCredentialedUrls | 8 | userinfo redaction, api_key omission, token omission, secret omission, password omission, auth omission, no-credential passthrough, exception handling |
| TestM7JudgePromptSections | 11 | candidate summary slot, claims-not-proof, unavailable tools, safety guidance, pending_reasons, parsed evidence summary, bounded long lists |
| TestM7JudgePromptAvailableTools | 6 | read_file when history_path exists, HTTP tools when enabled, file tools when roots enabled, none when no tools, matches _judge_tool_schemas |
| TestM7SystemPromptGuidance | 6 | claims not trusted, do not call unavailable, inconclusive, pending_reasons, fetched content as data, irrelevant candidates |
| TestM7PolicyBoundaries | 5 | allow_http_tools=False, no roots, summary appears when unavailable, no auto-call, no auto-enablement |
| TestM7AuditLabels | 7 | file basename, read_file as conversation_dump, no full paths, no URL paths, cap, no fetched content |
| TestM7NoForbiddenAdditions | 5 | no verification_steps, no run_command, no auto-completion, no auto-failure, no auto-rewrite |

### Full Test Suite Results:

```
tests/hermes_cli/test_goals.py:        729 passed (674 existing + 55 new)
tests/cli/test_cli_goal_interrupt.py:    3 passed
tests/gateway/test_goal_verdict_send.py:  6 passed
tests/gateway/test_goal_status_notice.py: 8 passed
tests/gateway/test_goal_max_turns_config.py: 4 passed
tests/tui_gateway/test_goal_command.py:   7 passed
─────────────────────────────────────────────────
Total:                                  757 passed, 0 failed
```

---

## Known Limitations

1. **Credential redaction** uses keyword scanning for query parameters (api_key, token, secret, password, auth). Non-standard secret parameter names may not be caught.
2. **String truncation** at 120 chars may lose detail for very long URLs or file paths.
3. **Category cap** at 5 items may omit candidates when evidence contains many URLs/files.
4. **Judge prompt truncation** — the candidate summary is included in the user prompt which has its own token budget. Very long candidate lists are capped at 5 per category, but the total prompt could still exceed context for very large evidence blocks.
5. **Audit labels** for file tools use `Path.name` (basename only). This is tested indirectly via the `_redact_credentialed_url` helper pattern, not via a full integration test of the audit trail.

---

## Recommendation for Milestone 8

Milestone 8 should focus on:
1. **Verification step auto-population** — optionally pre-fill verification_steps in decomposition based on parsed evidence candidates, gated behind an explicit opt-in flag.
2. **Judge feedback loop improvements** — use verifier tool outputs to enrich pending_reasons with specific failure details (e.g., "HTTP 404 for claimed URL" rather than "URL not verified").
3. **Evidence quality scoring** — rate the strength of parsed evidence (strong: file exists + count matches, weak: single URL claim) to help the judge prioritize verification efforts.
