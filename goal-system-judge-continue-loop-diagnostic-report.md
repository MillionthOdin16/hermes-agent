# Goal System Judge CONTINUE Loop Diagnostic Report

**Date:** 2026-05-14
**Code Changes:** Yes — goals.py (3 fixes), test_goals.py (15 new tests)

---

## 1. Session Inspection

The original `real-use-docstrings` session was inspected. The goal state showed:
- Goal: "Improve docstrings for _decompose_retry and _DECOMPOSE_RETRY_USER_TEMPLATE"
- Status: active
- Decomposed: True
- Checklist: 13 items (all pending)

The gateway was injecting `[Continuing toward your standing goal]` on every turn. The agent provided COMPLETION EVIDENCE multiple times but the judge kept returning CONTINUE.

---

## 2. Evidence Collected

**Critical finding:** The evidence parser's `_EVIDENCE_SECTION_RE` regex does NOT match `**bold:**` markdown format.

Test results:
```
MATCH : 'Checklist items addressed:'
MATCH : '- Checklist items addressed:'
MATCH : '* Checklist items addressed:'
MISS  : '**Checklist items addressed:**'
MISS  : '- **Checklist items addressed:**'
```

When the agent writes `**Checklist items addressed:**` (bold markdown), the parser finds the COMPLETION EVIDENCE block (`raw_present=True`) but extracts EMPTY content:
```
checklist_items_addressed: []
verification_performed: []
parse_warnings: ['no recognized section headers found']
```

The evidence summary sent to the judge said "Known gaps: section absent (unknown, not none)" and "Parse warnings: no recognized section headers found". The judge saw this and could not map evidence to checklist items.

---

## 3. Root-Cause Classification: D + E

**D. Parsed evidence is stored but not included correctly in judge prompt.**
The evidence was parsed but with empty content because the parser couldn't handle bold markdown format.

**E. Judge prompt is too strict or unclear and does not know how to mark items completed from structured evidence.**
The judge system prompt lacked guidance on semantic matching between evidence and checklist items.

---

## 4. Actual Root Cause

The `_EVIDENCE_SECTION_RE` regex pattern:
```python
r"^\s*(?:[-*]\s+)?((?:checklist|items|...)[^*:\n]*?)\s*\**\s*:[^\S\n]*([^\n]*)"
```

This handles:
- `Checklist items addressed:` ✓
- `- Checklist items addressed:` ✓
- `* Checklist items addressed:` ✓

But NOT:
- `**Checklist items addressed:**` ✗
- `- **Checklist items addressed:**` ✗

The `**` bold markers cause the regex to fail because:
1. The `(?:[-*]\s+)?` optional group tries `*` but expects whitespace after, fails
2. The keyword group starts at `**Checklist` but expects `checklist` directly
3. No match → section content is empty → judge sees "no recognized section headers"

---

## 5. Patches Made

### Fix 1: Bold format evidence parsing
Added `**` stripping as a pre-processing step before regex matching:
```python
normalized_block = re.sub(r"\*\*", "", block)
header_matches = list(_EVIDENCE_SECTION_RE.finditer(normalized_block))
```
This strips bold markers from the entire block before parsing. Clean, minimal, no regex changes needed.

### Fix 2: Loop detection guard
Added `consecutive_evidence_loops` and `last_evidence_hash` fields to GoalState. When the same evidence hash appears 3+ times with no checklist progress, the system short-circuits with a specific message:
```
"The same evidence has been evaluated repeatedly without progress.
Provide different evidence, identify the missing item, or ask the user for direction."
```
The counter resets on: different evidence hash, any checklist item transition.

### Fix 3: Semantic matching judge guidance
Added "SEMANTIC MATCHING" section to the judge system prompt:
```
SEMANTIC MATCHING: use the parsed COMPLETION EVIDENCE summary to
identify which checklist items may be satisfied. Do not require
exact wording match — use semantic match to checklist item intent.
```

---

## 6. Why Patches Are Narrow

- Fix 1: 2 lines changed in `_parse_completion_evidence()`. Only affects evidence parsing, not routing or evaluation.
- Fix 2: 4 new fields on GoalState + 35 lines of guard logic. Only triggers after 3 identical evidence submissions with no progress. Does not auto-complete items or bypass judge authority.
- Fix 3: 11 lines added to the judge system prompt. Only adds guidance, does not change evaluation logic.

---

## 7. Loop Detection Guard Behavior

- Tracks SHA-256 hash (16-char prefix) of the agent's response
- Same hash 3 times with no checklist progress → blocked continuation
- Different evidence → counter resets to 0
- Checklist item transitions → counter resets to 0
- New pending_reasons → counter does NOT reset (judge feedback is progress)
- Does NOT mark goal done
- Does NOT auto-complete items
- Does NOT bypass judge authority
- Old JSON compatible (fields default to 0/None)

---

## 8. Tests Added

| Class | Tests | What it verifies |
|-------|-------|-----------------|
| `TestLoopEvidenceParsing` | 7 | Bold format parsing, bullet format still works, mixed format, no-evidence |
| `TestLoopDetectionGuard` | 5 | Loop triggers after 3, resets on different evidence, resets on checklist progress, JSON roundtrip, old JSON compat |
| `TestLoopJudgePrompt` | 3 | Semantic matching in prompt, partial completion guidance, concrete evidence required |

**Total new tests: 15**

---

## 9. Full Test Results

```
tests/hermes_cli/test_goals.py:              961 passed
tests/cli/test_cli_goal_interrupt.py:          7 passed
tests/gateway/test_goal_verdict_send.py:       5 passed
tests/gateway/test_goal_status_notice.py:      4 passed
tests/gateway/test_goal_max_turns_config.py:   1 passed
tests/tui_gateway/test_goal_command.py:       11 passed
───────────────────────────────────────────────────
Total:                                        989 passed, 0 failed
```

---

## 10. Completion Authority Remains Judge/User Only

- Loop guard does NOT auto-complete items
- Loop guard does NOT mark goal done
- Loop guard returns "continue" with a specific message, not "done"
- Judge remains the sole authority for item completion
- User override semantics preserved

---

## 11. No Shell/Terminal Judge Tool Added

No shell, terminal, run_command, bash, or exec judge tool was added. The existing tool set remains: `read_file`, `http_status`, `http_get_text`, `file_exists`, `count_lines`, `read_text_file`.

---

## 12. Known Limitations

1. **Loop guard threshold is hardcoded at 3.** Could be made configurable but 3 is a reasonable default.
2. **Evidence hash is response-level, not evidence-block-level.** If the agent adds different preamble text but the same evidence block, the hash changes and the guard resets. This is acceptable — the agent is at least producing different output.
3. **Bold stripping removes ALL `**` from the block.** If `**` appears in content (not headers), it's stripped. This is safe because `**` is decorative in evidence blocks.
4. **Semantic matching guidance is prompt-level, not enforced.** The judge model may still not follow the guidance. The loop guard is the safety net.

---

## 13. Recommendation

**Continue real use.** The root cause was the evidence parser's inability to handle bold markdown format. This is now fixed. The loop guard prevents infinite loops even if the judge still returns CONTINUE. The semantic matching guidance helps the judge map evidence to items.

The next real-use session should verify:
1. Bold-format COMPLETION EVIDENCE is parsed correctly
2. Judge marks items as completed when evidence is clear
3. Loop guard triggers if the same evidence is repeated 3+ times
4. Goal completes when all items are terminal
