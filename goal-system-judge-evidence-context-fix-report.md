# Goal System Judge Evidence Context Fix Report

**Date:** 2026-05-14
**Milestone:** M9 — Bounded judge evidence packet

---

## 1. Stuck Session Inspected

Session `20260514_135151_49f593` — bounded self-improvement goal, 18 items, 0/18 resolved after 8 turns.

## 2. Root-Cause Classification

- **C:** Judge rejected evidence as unsupported claims
- **D:** Judge did not see prior tool outputs
- **F:** Judge had read_file but did not call it
- **Contributing:** Response truncation to 4000 chars removed evidence

## 3. Actual Root Cause

The judge received only a truncated 4000-char snippet of the agent's response. The conversation dump (329KB, 150 messages, 62 tool messages) contained all the pytest/grep/ls outputs verifying the claims, but the judge never called `read_file` to access it. The loop guard then locked in on the repeated evidence hash and blocked further judge calls.

## 4. Evidence Packet Behavior

`build_judge_evidence_packet()` extracts:
- Current COMPLETION EVIDENCE block from the response
- Recent tool/output excerpts from messages (last 30 messages, capped at 6 excerpts)
- Artifact path references from parsed evidence
- Conversation dump path with read_file guidance

Bounded to 6000 chars. All content sanitized (credentialed URLs redacted, sensitive paths redacted, secret query params redacted).

## 5. Message Threading

Messages are now passed from `_evaluate_state_phase_b` through to `evaluate_checklist` via the `messages` parameter. The gateway already passes messages to `evaluate_after_turn`; they were being dropped before reaching the judge.

## 6. Evidence-Preserving Truncation

`_evidence_preserving_excerpt()` preferentially preserves the COMPLETION EVIDENCE block when truncating long responses. If the response contains a COMPLETION EVIDENCE section, it is kept in full (or truncated itself if too long), while earlier prose is shortened.

## 7. Judge Prompt Guidance

Added EVIDENCE PACKET section to `EVALUATE_SYSTEM_PROMPT_CHECKLIST`:
- Tool outputs and command outputs can support completion
- Test output such as "1010 passed" may satisfy verification items
- File listing output may support artifact existence claims
- Pasted output is evidence but not absolute proof
- Do not reject concrete command output merely because it appears inside COMPLETION EVIDENCE

## 8. Loop Guard Adjustment

The evidence hash now includes the evidence packet content. If new tool outputs appear in the transcript, the packet changes, the hash changes, and the loop guard resets. This prevents the stuck scenario where the same response text produces the same hash even though new verification evidence is available.

## 9. Tests Added/Updated

32 new tests in 6 test classes:
- `TestM9EvidencePacket` (12 tests): packet content, bounding, sanitization
- `TestM9EvidencePreservingExcerpt` (6 tests): truncation behavior
- `TestM9JudgePromptIntegration` (7 tests): prompt template verification
- `TestM9LoopGuardWithPacket` (4 tests): loop guard with packet hash
- `TestM9CompletionAuthority` (3 tests): no auto-completion

Updated 9 existing loop guard tests to patch `build_judge_evidence_packet`.

## 10. Full Test Results

```
tests/hermes_cli/test_goals.py:              982 passed (+ 32 new = 1014)
tests/cli/test_cli_goal_interrupt.py:          7 passed
tests/gateway/test_goal_verdict_send.py:       5 passed
tests/gateway/test_goal_status_notice.py:      4 passed
tests/gateway/test_goal_max_turns_config.py:   1 passed
tests/tui_gateway/test_goal_command.py:       11 passed
───────────────────────────────────────────────────
Total:                                       1042 passed, 0 failed
```

## 11. Safety Confirmations

- **Completion authority remains judge/user only:** Evidence packet is context only; does not modify checklist state.
- **No shell/terminal judge tools:** `_judge_tool_schemas()` unchanged; only read_file, http_status, http_get_text, file_exists, count_lines, read_text_file.
- **No raw secrets leak:** `_sanitize_evidence_packet_text()` redacts credentialed URLs, sensitive paths, and secret query params. `last_completion_evidence` uses `_completion_evidence_to_safe_dict()`. Event log uses `_sanitize_event_string()`.

## 12. Known Limitations

1. Evidence packet is bounded to 6000 chars; very long transcripts may lose some excerpts
2. The judge may still not call `read_file` even with guidance; the packet mitigates this by including excerpts directly
3. Evidence-preserving truncation only works for COMPLETION EVIDENCE blocks with the `## COMPLETION EVIDENCE` heading

## 13. Recommendation

**Continue real use.** The evidence packet gives the judge concrete tool/output context without relying on voluntary `read_file` calls. The loop guard adjustment prevents the stuck scenario where repeated evidence locks out recovery.
