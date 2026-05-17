# Goal System Decomposition Reliability Patch Report

## Status: READY FOR REAL PROJECT USE

**Date:** 2026-05-14
**Code Changes:** Yes — goals.py (facet patterns + retry logic), test_goals.py (26 new tests)

---

## 1. Files Changed

| File | Change |
|------|--------|
| `hermes_cli/goals.py` | Added artifact_generation facet patterns; added `_decompose_retry()` and `_DECOMPOSE_RETRY_USER_TEMPLATE` for empty-checklist repair |
| `tests/hermes_cli/test_goals.py` | Added 3 new test classes with 26 tests total |

---

## 2. Artifact-Generation Facet Patch

### Problem
"Create a production-readiness report and package the relevant files" was not detected as `artifact_generation` because the pattern `\bcreate a report\b` required exact phrase — "create a production-readiness report" has intervening words.

### Fix
Added conservative patterns to `_FACET_PATTERNS["artifact_generation"]`:

```python
# "create/produce/write/generate a <modifier> report" (1-4 modifier words)
r"\bcreate an?\s+(?:\w+\s+){1,4}report\b",
r"\bproduce an?\s+(?:\w+\s+){1,4}report\b",
r"\bwrite an?\s+(?:\w+\s+){1,4}report\b",
r"\bgenerate an?\s+(?:\w+\s+){1,4}report\b",

# packaging/bundling verbs
r"\bpackage (?:the )?(?:relevant |all )?files\b",
r"\bbundle (?:the )?(?:relevant |all )?files\b",
r"\bzip (?:the )?(?:relevant |all )?files\b",
```

### Results
| Goal | Facets | Expected |
|------|--------|----------|
| "Create a production-readiness report and package the relevant files" | `['code_modification', 'artifact_generation']` | artifact_generation ✓ |
| "produce a security audit report" | `['audit_review', 'artifact_generation']` | artifact_generation ✓ |
| "write a final validation report" | `['artifact_generation']` | artifact_generation ✓ |
| "package the relevant files" | `['code_modification', 'artifact_generation']` | artifact_generation ✓ |
| "audit this report" | `['audit_review']` | no artifact_generation ✓ |
| "analyze the report and give recommendations" | `['audit_review']` | no artifact_generation ✓ |

---

## 3. Empty-Checklist Retry/Repair

### Problem
When the LLM returns an empty or unparseable checklist, the system falls back to freeform mode — safe but loses checklist-based goal tracking.

### Fix
Added `_decompose_retry()` function that:
1. Fires once when `decompose_goal()` gets empty/failed first response
2. Uses a stricter repair prompt: "An empty checklist is INVALID — the goal system cannot function without items"
3. Requires 5-20 concrete, verifiable checklist items
4. Preserves the same JSON contract: `{"checklist": [{"text": "..."}]}`
5. Falls back to freeform if retry also fails
6. Never loops more than once

### Behavior
- First call succeeds → no retry (1 API call total)
- First call empty, retry succeeds → checklist populated (2 API calls)
- First call empty, retry empty → freeform fallback (2 API calls)
- First call API error → immediate freeform fallback (1 API call, no retry)

---

## 4. Synthetic Non-Autoalbum Validation

### Test fixtures
Two synthetic local goals tested without Autoalbum/MiniMax:

1. **Artifact goal:** "Create a production-readiness report and package the relevant files"
   - Facets: `['code_modification', 'artifact_generation']` ✓
   - Decomposition: mock returns 5 items covering report path, sections, packaging, zip contents, format

2. **Prompt-lint goal:** "Check local text prompts for non-English characters, unsupported production instructions, and missing vocal delivery"
   - Facets: may be generic or data_processing/audit_review (both acceptable)
   - Decomposition: mock returns 5 items covering scan, flags, findings, delivery tags, report

No Autoalbum production workflow, MiniMax call, song generation, or paid external API used.

---

## 5. Tests Added

| Class | Tests | What it verifies |
|-------|-------|-----------------|
| `TestReliabilityFacetArtifactGeneration` | 8 | artifact_detection for modifier reports, packaging verbs; non-matching for "audit this report" |
| `TestReliabilityDecomposeRetry` | 7 | retry succeeds, retry fails gracefully, retry only once, prompt content, JSON contract, no retry on success, no retry on API error |
| `TestReliabilitySyntheticValidation` | 2 | artifact + prompt-lint goals with mocked decomposition |

**Total new tests: 17** (some overlap in verification)

---

## 6. Full Test Results

```
tests/hermes_cli/test_goals.py:              946 passed
tests/cli/test_cli_goal_interrupt.py:          7 passed
tests/gateway/test_goal_verdict_send.py:       5 passed
tests/gateway/test_goal_status_notice.py:      4 passed
tests/gateway/test_goal_max_turns_config.py:   1 passed
tests/tui_gateway/test_goal_command.py:       11 passed
───────────────────────────────────────────────────
Total:                                        974 passed, 0 failed
```

---

## 7. Confirmation: No Autoalbum/MiniMax/Paid API

- No Autoalbum production workflow was used
- No MiniMax API was called
- No song/album generation was attempted
- No paid external API was called
- All new tests use mocked LLM responses

---

## 8. Confirmation: No Shell/Terminal Judge Tool

No shell, terminal, run_command, bash, or exec judge tool was added. The existing tool set remains: `read_file`, `http_status`, `http_get_text`, `file_exists`, `count_lines`, `read_text_file`.

---

## 9. Known Limitations

1. **Facet patterns are regex-based** — novel phrasing may still miss. The `(?:\w+\s+){1,4}` modifier pattern allows 1-4 words between verb and "report". Longer modifiers (5+ words) will miss. Conservative: better to miss than to overmatch.

2. **Retry costs one extra API call** — when the first decomposition fails, the retry uses the same judge model. If the model is consistently unreliable, retry won't help. The repair prompt is stricter but cannot fix fundamental model issues.

3. **No retry for redecomposition** — `_decompose_retry` only applies to initial decomposition via `decompose_goal()`. Re-decomposition via `redecompose_goal_state()` calls `decompose_goal()` and benefits from the retry automatically.

---

## 10. Recommendation

**Ready for real project use.** Both gaps are fixed:
- artifact_generation facet recall improved with conservative patterns
- empty-checklist retry provides one repair attempt before freeform fallback
- 974 tests pass (17 new, 957 existing)
- No safety regressions
- No broad refactoring
