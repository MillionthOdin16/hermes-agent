# Hermes Goal System Forward Plan

## Current Read

The goal system is past the point where more speculative hardening is the best use of time. The active-goal grounding issue is fixed, the evidence ledger and missing-evidence plan are durable, scope control exists, and `/goal trace json` now exposes enough structured state to validate behavior without scraping human text.

The trace harness is now sufficient as a safety baseline. Stage 4 harness integration has moved from text extraction into the first narrow verifier producer: approved-root file artifact existence checks can now contribute ledger evidence without moving completion authority out of the judge/user lifecycle. A deterministic local harness still exists at `scripts/goal_trace_validation.py`, but it should now be used as a regression smoke test instead of the main workstream.

## Guiding Principles

- Keep completion authority inside the trusted goal core.
- Treat judge/user provenance as the only completion authority.
- Let plugins, hooks, subagents, skills, and verifier packs produce evidence only.
- Do not let evidence plans, trace data, or parsed completion evidence complete checklist items.
- Keep the decomposition JSON contract unchanged.
- Preserve strict source labels and secret/path redaction.
- Prefer narrow, test-backed changes over broad rewrites.

## Phase 1: Real-Use Validation

Run a small matrix of realistic goals and capture `/goal trace json` after each meaningful transition. Start with the deterministic harness, then add live/manual sessions only for behavior the harness cannot model.

Baseline command:

```bash
venv/bin/python scripts/goal_trace_validation.py
```

Scenarios:

- Simple goal: a trivial answer or single response task.
- Medium goal: a small code or documentation task with verification.
- Complex goal: audit, patch, test, and report.
- Missing-evidence goal: a task where the judge should request exact proof.
- Active-goal mismatch goal: active goal A plus temporary goal B.
- Scope-mismatch goal: a simple task that could be over-decomposed.

Capture for each scenario:

- active session id
- chosen decomposition scope
- checklist totals and pending count
- missing evidence plan
- completion evidence summary
- last route
- judge calls made/skipped
- recent events
- final status

The current deterministic harness covers:

- `simple_scope`: a trivial goal must remain compact and report `scope: simple`
- `missing_evidence_to_done`: rejected proof must create a missing-evidence plan, then clear when proof is accepted
- `active_goal_mismatch`: a known temporary session id such as `normal-task-validation` must not satisfy the active goal

Acceptance criteria:

- active identity is always clear
- simple tasks do not explode into large checklists
- complex tasks retain enough checklist depth
- missing-evidence prompts are concrete
- temporary sessions never satisfy active goals
- trace JSON is sufficient to explain the observed behavior
- validation reports remain JSON-serializable and sanitized

## Phase 2: Patch Observed Failures

Use the validation output to decide the next patch. Do not patch speculative edge cases without a failing scenario or clear test gap.

Likely patch categories:

- Evidence classifier refinement if common proof types are misclassified.
- Scope-control threshold tuning if simple or complex goals land in the wrong bucket.
- Continuation prompt wording if missing-evidence guidance is too vague.
- Loop guard tuning if repeated rejected evidence still churns.
- Trace schema additions only if validation cannot explain a failure.

Acceptance criteria:

- each patch has a focused regression test
- required cross-surface goal tests remain green
- no completion authority or judge tool boundaries change

## Phase 3: Conditional Stage 3D

Stage 3D should remain conditional. Implement it only if real validation shows persistent invalid checklist shape, repeated N/A churn, or scope mismatch loops.

If needed, Stage 3D should add:

- conservative checklist mismatch detection
- audited re-decomposition decisions
- preservation of terminal and user-overridden items
- pause-on-repeated-mismatch behavior instead of endless looping

Do not implement broad adaptive planning or learned behavior in this phase.

## Phase 4: Harness Integration

Stage 4 has started with the first narrow implementation boundary: external integrations can record sanitized ledger evidence through `GoalManager.record_external_evidence()`. The gateway now wires two real producer surfaces into that boundary before goal judging:

- gateway event hooks returning evidence from `goal:evidence`
- plugin lifecycle hooks returning evidence from `goal_external_evidence`

Current implementation boundary:

- plugins/hooks/MCP/skills/subagents may produce evidence entries through explicit source labels
- verifier packs may add ledger evidence
- external integrations may not mark checklist items complete
- source labels must remain trustworthy
- tool output evidence must come only from actual tool-role messages
- `tool_output` is rejected by the external-evidence API so plugins cannot masquerade as tool-role evidence
- producer payloads are skipped on validation failure instead of breaking the goal loop
- repeated identical ledger entries are deduplicated so evidence collection does not create artificial progress
- the loop guard fingerprints stable proof signals without including mutable ledger growth

Implemented concrete producer:

- `plugins/goal_evidence/basic` is a bundled backend that registers `goal_external_evidence`
- it extracts bounded test-result and artifact/path summaries from the current turn context
- it can verify existing file artifacts under `HERMES_GOAL_FILE_VERIFIER_ROOTS`
- it does not run commands, inspect file contents, or decide completion
- gateway integration records its payloads as `source=plugin` ledger entries before judging

Additional reliability hardening now in place:

- decomposition failure creates a minimal auditable checklist instead of falling back to unsafe freeform judging
- final completion judgments require an explicit checklist-to-evidence mapping covering artifacts, verification results, known gaps, blockers, exclusions, and remaining work
- judge feedback and evidence ledger entries are deduplicated across repeated identical turns

Next Stage 4 slices should stay thin:

- add another verifier pack for one narrow domain where actual verification is already available
- expose ledger evidence in trace/status only if diagnosis needs it
- add tests proving produced evidence reaches the judge packet without completing items
- keep verifier packs as evidence producers, not completion authorities

## Immediate Development Step

The lightweight validation harness has been added and Stage 4 evidence ingestion has begun. Keep both as bounded support mechanisms, not authority paths.

Next immediate step: broaden Stage 4 only after observing real sessions with the file verifier. The best next candidate is HTTP status evidence through the existing constrained verifier policy, kept ledger-only.
