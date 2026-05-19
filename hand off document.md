# Hermes Goal System Handoff

## Purpose

This document is the transition note for the next agent working on the Hermes goal system. It captures the current implementation state, what was changed during this session, what was verified, and what still needs to happen before the goal harness can be considered mature.

The work completed across the recent goal-system sessions focused on making the goal core more reliable, more observable, and harder to fool. The active-goal grounding bug is fixed. Stage 3A, 3B, and the first Stage 3C evidence-planning slices are implemented. The code now has clearer diagnostics, stronger persistence safety, a deterministic trace-validation harness, the first Stage 4 evidence-ingestion boundary, and the first narrow file-artifact verifier producer.

## Current Assessment

The system is in a healthy state relative to the intended architecture:

- completion authority remains in the trusted goal core
- temporary `GoalManager` sessions cannot satisfy the active goal
- `/goal pause <reason>` pauses the active goal instead of creating a new one
- secret and sensitive path redaction is preserved on read/write/render paths
- the goal system is now more explainable to users because scope, evidence, and trace state are surfaced explicitly

The main remaining work is now harness integration beyond the first verifier slice: wire additional plugins/hooks/MCP/skills/subagents/verifier packs into the evidence ledger without moving completion authority out of the trusted goal core.

## What Was Completed

### 1. Active-goal grounding and liveness protection

This was the highest-priority reliability bug.

What now happens:

- continuation prompts include the active `session_id`
- status output includes the active identity
- the prompt warns that temporary `GoalManager` sessions do not satisfy the active goal
- if a completion claim cites another known session, the system logs `active_goal_mismatch`
- repeated mismatches pause the goal using the existing paused/stalled semantics
- the active checklist remains unresolved in that case

Why this matters:

- the agent can no longer complete a temporary diagnostic goal and incorrectly claim the active Telegram/CLI/gateway goal is done
- the user can see exactly which session is active, which session was cited, and why the claim was rejected

### 2. Stage 3A evidence planning

The judge feedback path is now durable and actionable.

What was added:

- `MissingEvidence` records for each pending checklist item
- persistence of missing evidence through `GoalState` JSON round-trips
- continuation prompts that include a missing-evidence block
- exact missing proof guidance
- redaction of sensitive paths and credential-like text on write and on load
- sanitization of legacy judge feedback so old state does not reintroduce raw secrets

Behavioral result:

- when the judge says a checklist item is still missing proof, the agent gets a concrete next prompt instead of only a generic “continue”
- missing evidence is no longer hidden in the judge prompt history; it is first-class state

### 3. Stage 3B adaptive scope control

The decomposer now right-sizes checklist generation instead of always over-expanding.

What was added:

- deterministic `simple`, `medium`, and `complex` decomposition scope classification
- scope-control guidance in the decomposition prompt
- capped and deduplicated checklist generation for simple goals
- larger checklist budgets preserved for complex goals
- persisted scope metadata in `GoalState`
- scope visible in `status_line()` and in the event log

Behavioral result:

- trivial goals do not get inflated into project-scale checklists
- complex goals still get enough checklist depth to verify real work
- the scope decision is auditable after the fact

### 4. Trace diagnostics

Read-only `/goal trace` support was added across the command surfaces.

Coverage:

- CLI
- gateway
- TUI gateway

Trace output includes:

- session id
- goal status
- goal text
- turn budget and turn usage
- checklist progress
- decomposition scope and bounds
- facets
- last verdict and last reason
- last route
- judge call counts
- missing evidence count
- false-completion counters
- mismatch counters
- recent sanitized goal events

Structured trace output is also available through `/goal trace json` and `/goal trace --json` on CLI, gateway, and TUI. This returns a sanitized JSON object for automation and validation scripts, avoiding brittle parsing of the human-readable trace text.

Why this matters:

- it gives the next agent a compact diagnostic view without needing to inspect multiple files or prompt history
- it makes it easier to validate whether the core harness is behaving as expected during real sessions

### 5. Stage 3C evidence-quality planning

Missing evidence now carries a little more structure than just rejection text.

What was added:

- `evidence_quality`
- `next_action`
- bounded `rejected_attempts`

The missing-evidence planner now classifies evidence into categories like:

- `tool_output`
- `verifier_output`
- `artifact`
- `user_claim`
- `judge_feedback`
- fallback `agent_claim`

Behavioral result:

- the continuation prompt can now say what kind of evidence is needed and what to avoid repeating
- repeated generic proof gets less room to loop forever
- evidence planning stays deterministic and does not steal completion authority

### 6. Deterministic trace validation harness

A repeatable local report generator now exists at [scripts/goal_trace_validation.py](/home/opc/.hermes/hermes-agent/scripts/goal_trace_validation.py).

What it does:

- runs mocked, deterministic goal scenarios against the real `GoalManager`
- emits sanitized trace snapshots as JSON
- avoids external APIs and paid services
- does not create a new completion authority path
- covers simple scope, missing-evidence-to-done, and active-goal mismatch behavior

Run it with:

```bash
venv/bin/python scripts/goal_trace_validation.py
```

The harness is covered by [tests/hermes_cli/test_goal_trace_validation.py](/home/opc/.hermes/hermes-agent/tests/hermes_cli/test_goal_trace_validation.py).

### 7. Stage 4 external evidence boundary

The first Stage 4 implementation slice is in [hermes_cli/goals.py](/home/opc/.hermes/hermes-agent/hermes_cli/goals.py).

What was added:

- `GoalManager.record_external_evidence()`
- external source labels: `verifier`, `plugin`, `hook`, `skill`, `subagent`, `mcp`
- explicit rejection of `tool_output` through the external-evidence API
- ledger-only persistence for external evidence
- sanitized event log entry `external_evidence_recorded`
- gateway hook collection from `goal:evidence`
- plugin hook collection from `goal_external_evidence`
- bundled `goal_evidence/basic` producer for test-result and artifact/path summaries
- approved-root file existence verification from `plugins/goal_evidence/basic`
- deduplicated evidence ledger entries
- stable repeated-evidence loop fingerprinting that ignores ledger growth

Important behavior:

- external evidence does not mark checklist items complete
- external evidence does not mark the goal done
- completion authority remains judge/user only
- only actual role=`tool` messages can create `tool_output` ledger entries
- diagnostic-only managers do not mutate evidence state
- invalid producer payloads are skipped without breaking the goal loop
- the bundled producer does not run commands, inspect file contents, or decide completion
- file verification is limited to existing files under `HERMES_GOAL_FILE_VERIFIER_ROOTS`

### 8. Goal-loop and completion-audit hardening

The recent audit found three reliability gaps that are now patched.

What was added:

- repeated identical evidence uses a stable fingerprint that excludes mutable ledger growth
- duplicate ledger entries return the existing entry instead of extending the ledger
- decomposition failure creates a minimal auditable checklist instead of falling back to freeform judging
- checklist judge prompts require a checklist-to-evidence completion audit covering artifacts, verification results, known gaps, blockers, exclusions, and remaining work

Behavioral result:

- repeated unproductive turns can actually trip the loop guard
- external evidence and judge feedback cannot create endless synthetic novelty
- every active goal keeps checklist-mode safety even if the decomposer fails
- final completion claims must map evidence to checklist items instead of relying on a broad closing assertion

## Implementation Map

The main load-bearing code paths are:

- [hermes_cli/goals.py](/home/opc/.hermes/hermes-agent/hermes_cli/goals.py)
- [cli.py](/home/opc/.hermes/hermes-agent/cli.py)
- [gateway/run.py](/home/opc/.hermes/hermes-agent/gateway/run.py)
- [tui_gateway/server.py](/home/opc/.hermes/hermes-agent/tui_gateway/server.py)

The main test coverage lives in:

- [tests/hermes_cli/test_goals.py](/home/opc/.hermes/hermes-agent/tests/hermes_cli/test_goals.py)
- [tests/hermes_cli/test_goal_trace_validation.py](/home/opc/.hermes/hermes-agent/tests/hermes_cli/test_goal_trace_validation.py)
- [tests/cli/test_cli_goal_interrupt.py](/home/opc/.hermes/hermes-agent/tests/cli/test_cli_goal_interrupt.py)
- [tests/gateway/test_goal_status_notice.py](/home/opc/.hermes/hermes-agent/tests/gateway/test_goal_status_notice.py)
- [tests/tui_gateway/test_goal_command.py](/home/opc/.hermes/hermes-agent/tests/tui_gateway/test_goal_command.py)

## Verified Behavior

The following were verified with the focused and required suites:

- temporary goal B cannot complete active goal A
- active-goal mismatch is detected and logged
- repeated false completion claims can pause the goal
- `/goal pause <reason>` pauses the existing goal
- `/goal trace` is read-only
- scope decisions persist in state and show up in status output
- missing evidence survives persistence and round-trip load/save
- sensitive paths remain redacted
- the trace-validation report is JSON-serializable and redacts sensitive strings
- external evidence can be recorded from verifier-style producers without completing a goal
- external evidence cannot claim `source=tool_output`
- gateway/plugin evidence producers are collected before goal judging
- repeated identical evidence trips the real Phase-B loop guard
- decomposition failure synthesizes a minimal checklist
- duplicate ledger entries are deduplicated
- completion audit wording is present in the judge prompts
- approved-root file-artifact verification produces ledger-only `verification_summary` evidence
- `ruff check`, `py_compile`, and `git diff --check` passed on touched files

Representative test outcomes from the final runs:

```bash
venv/bin/pytest tests/hermes_cli/test_goals.py tests/hermes_cli/test_goal_trace_validation.py tests/cli/test_cli_goal_interrupt.py tests/gateway/test_goal_verdict_send.py tests/gateway/test_goal_status_notice.py tests/gateway/test_goal_max_turns_config.py tests/tui_gateway/test_goal_command.py -q --tb=short
# 114 passed in 7.21s
```

Focused Stage 4 boundary tests:

```bash
venv/bin/pytest -o addopts='' tests/hermes_cli/test_goals.py::TestExternalEvidenceIngestion -q --tb=short
# 3 passed in 1.08s
```

Focused Stage 4 gateway producer tests:

```bash
venv/bin/pytest -o addopts='' tests/gateway/test_goal_verdict_send.py::test_goal_gateway_hook_external_evidence_is_recorded_before_judge tests/gateway/test_goal_verdict_send.py::test_goal_plugin_external_evidence_rejects_tool_output_source -q --tb=short
# 2 passed in 1.51s
```

Bundled concrete producer tests:

```bash
venv/bin/pytest -o addopts='' tests/plugins/test_goal_evidence_plugin.py tests/gateway/test_goal_verdict_send.py::test_goal_bundled_evidence_plugin_feeds_gateway_ledger -q --tb=short
# 3 passed
```

Focused reliability hardening tests:

```bash
venv/bin/python -m pytest -o addopts='' tests/hermes_cli/test_goals.py::TestEvidencePacketBuilding::test_repeated_evidence_fingerprint_ignores_ledger_growth tests/hermes_cli/test_goals.py::TestGoalScenarioRegression::test_repeated_identical_evidence_trips_loop_guard_with_real_phase_b tests/hermes_cli/test_goals.py::TestGoalScenarioRegression::test_decompose_failure_synthesizes_minimal_checklist_instead_of_freeform tests/hermes_cli/test_goals.py::TestGoalScenarioRegression::test_evidence_ledger_deduplicates_identical_entries tests/hermes_cli/test_goals.py::TestGoalScenarioRegression::test_checklist_judge_prompt_requires_completion_audit_mapping tests/plugins/test_goal_evidence_plugin.py::test_goal_evidence_plugin_verifies_existing_artifact_under_approved_root -q
# 6 passed
```

The new harness test was also run directly:

```bash
venv/bin/pytest -o addopts='' tests/hermes_cli/test_goal_trace_validation.py -q --tb=short
# 2 passed in 1.97s
```

## File-Level Changes

### `hermes_cli/goals.py`

This file received the majority of the work.

Implemented areas:

- active-goal mismatch detection
- continuation prompt identity warning
- diagnostic trace rendering
- decomposition scope classification
- scope-controlled checklist capping and deduplication
- persisted decomposition scope metadata
- missing evidence planning
- evidence-quality classification
- rejected evidence attempt tracking
- structured trace JSON via `trace_dict()` and `render_trace_json()`
- redaction and load sanitization for legacy judge feedback

### `cli.py`

- added `/goal trace` handling in the interactive CLI path
- kept `/goal pause` semantics unchanged except for better observability

### `gateway/run.py`

- added `/goal trace` handling for gateway commands
- preserved goal pause/resume/clear/done behavior
- kept pending continuation cleanup behavior intact

### `tui_gateway/server.py`

- added `/goal trace` handling to the TUI command dispatch
- preserved the existing send/exec behavior for other `/goal` subcommands

### Tests

The tests now cover:

- temporary session isolation
- repeated mismatch pause behavior
- status and prompt identity warnings
- scope control
- missing evidence plans
- redaction on persistence and load
- evidence-quality classification
- rejected attempt tracking
- `/goal trace` on CLI/gateway/TUI
- `/goal trace json` on CLI/gateway/TUI
- deterministic trace report generation
- trace report sanitization
- external evidence ingestion
- external evidence source-trust enforcement
- diagnostic-only external evidence no-op behavior
- gateway `goal:evidence` hook ingestion
- plugin `goal_external_evidence` hook ingestion
- bundled `goal_evidence/basic` producer registration and extraction
- end-to-end gateway ledger ingestion from the bundled producer

## What Needs To Happen Next

### Priority 1: Add the next stronger verifier pack

The generic producer surfaces are connected, and a bundled text-extraction producer plus approved-root file verifier exists. The next producer should produce a different kind of stronger evidence.

Best first candidates:

- HTTP status checks through existing constrained verifier policy
- a skill/subagent handoff that reports a bounded artifact or test result with source `skill` or `subagent`

Acceptance criteria:

- source label is explicit and not `tool_output`
- summary, paths, command, and result fields are sanitized
- evidence is visible to later judge evaluation through the ledger
- no checklist item is completed by the producer
- tests prove the integration path end to end

### Priority 2: Keep validation lightweight

Use `scripts/goal_trace_validation.py` as a smoke/regression report. Extend it only when a Stage 4 producer introduces a new meaningful scenario.

### Priority 3: Refine evidence-quality planning

The classifier is deterministic and intentionally narrow. That is correct for now, but it will need follow-up if real usage shows misclassification.

Potential refinements:

- more specific template text for common evidence types
- better detection of artifact-oriented tasks vs. verifier-oriented tasks
- stronger differentiation between user-supplied proof and tool-supplied proof
- optional short summary of the last rejected proof category

### Priority 4: Decide whether Stage 3D is needed

Stage 3D should only happen if real usage shows persistent scope mismatch or checklist churn.

If needed, it should focus on:

- detecting invalid checklist shape early
- re-decomposing only when the checklist is clearly wrong
- preserving terminal and user-overridden items
- pausing cleanly if mismatch keeps repeating

If real sessions look stable, Stage 3D can stay deferred.

## Risks And Open Questions

1. The external evidence API is intentionally low-level.
   - It records ledger entries and gateway/plugin hooks feed it.
   - The next slice should add one concrete producer rather than broadening the interface.

2. Evidence classification may be too coarse for some real goals.
   - The current heuristics are good enough to steer the next step.
   - They may need tuning after practical use.

3. Scope control is deterministic, not adaptive in a learned sense.
   - That is intentional for this phase.
   - If real tasks regularly land in the wrong scope bucket, the thresholds should be adjusted with tests.

4. Trace output is useful, but it may need a smaller or more structured version later.
   - It currently favors completeness over compactness.
   - A dedicated `/goal trace --brief` or structured JSON trace could be useful later.

5. The system is verified by tests, but not yet by broad real-world Stage 4 producers.
   - The next agent should wire one additional producer before broadening the interface.

6. File verification proves existence only.
   - It does not read contents or prove semantic correctness.

## Guardrails For The Next Agent

- Do not move completion authority out of the goal core.
- Do not weaken redaction of secret or credential paths.
- Do not change the decomposition JSON contract.
- Do not let evidence plans auto-complete checklist items.
- Do not treat temporary or diagnostic sessions as proof for the active goal.
- Keep future changes narrow and test-first.

## Suggested Next Agent Workflow

1. Read `hermes_cli/goals.py` first, then the tests listed above.
2. Inspect `GoalManager.record_external_evidence()` and `TestExternalEvidenceIngestion`.
3. Inspect `GatewayRunner._record_goal_external_evidence()` and the two Stage 4 gateway tests.
4. Inspect `plugins/goal_evidence/basic`.
5. Choose one additional verifier-style producer to return a `goal_external_evidence` or `goal:evidence` payload.
6. Add tests proving ledger persistence, sanitization, source labeling, and no auto-completion.
7. Run the trace harness and required goal suite.
8. Only after one verifier pack is stable, broaden to MCP/skills/subagents.

## Summary

The goal core is now substantially more robust than it was at the start of this session. The active-goal bug is fixed, scope control is in place, missing evidence is first-class, loop detection is stable against ledger growth, and gateway/plugin Stage 4 surfaces now contribute evidence without taking completion authority. A bundled text-extraction producer and approved-root file verifier are in place; the next work should add a different verifier pack through the same boundary.
