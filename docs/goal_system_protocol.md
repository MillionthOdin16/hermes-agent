---
name: goal-system-operating-protocol
description: >
  Operating protocol for the Hermes goal system. Defines authority boundaries,
  evidence requirements, safety constraints, and development workflow for
  goal-system changes. Use when modifying goals.py, goal tests, or goal-related
  code. Load alongside goal-system-architecture for full context.
version: 1.0.0
triggers:
  - modifying goals.py
  - goal system changes
  - goal system development
  - goal system review
---

# Goal System Operating Protocol

## Authority Boundaries

**Judge is the authority for completion.** The judge decides when checklist items
are complete and when the goal is done. No other component may auto-complete items.

**User override is authoritative.** When a user marks an item complete or
overrides the goal, that action is final and recorded with `resolved_by="user"`.

**Parsed evidence is claims, not proof.** Structured COMPLETION EVIDENCE is
parsed and presented to the judge as claims to evaluate. Parsing never modifies
checklist state.

**Verifier candidates are claims, not proof.** URLs, files, counts, and
artifacts extracted from evidence are presented to the judge as verification
candidates. They do not auto-enable tools or auto-complete items.

## Safety Constraints

**No shell/terminal/run_command judge tools.** Judge verifier tools are limited
to safe read-only operations: read_file, http_status, http_get_text, file_exists,
count_lines, read_text_file. No shell execution is permitted.

**Verifier tools are policy-gated.** HTTP tools require explicit `allow_http_tools=True`
or goal context containing HTTP signals. File tools require explicit safe root paths.
Policy is evaluated per-judge-call, not globally.

**Sensitive data is redacted.** URLs with credentials are redacted or omitted.
Sensitive file paths (.ssh, .env, credentials) are redacted in judge-facing
summaries and stored evidence. Raw responses are never stored in audit fields.

**Re-decomposition preserves progress.** When re-decomposition occurs:
- Completed items are preserved
- User overrides are preserved
- Judge feedback is preserved
- A cap (default 3) prevents infinite re-decomposition

## Evaluation Routing

**Deterministic pre-judge routing** decides whether a judge call is needed:
- `call_judge`: evidence, claims, URLs, file paths, counts, or verbs present
- `skip_intent_only`: agent described intent without action
- `skip_no_actionable_evidence`: empty or non-evidentiary response
- `skip_blocked_user_input`: agent needs user input to proceed
- `skip_blocked_tooling`: tool/access failure
- `skip_goal_inactive`: goal is not active

**Work phases** (deterministic labels for audit):
- `explore`: inspecting/researching without deliverable
- `plan`: describing intent or next steps
- `implement`: concrete action with evidence verbs
- `verify`: testing/verifying results
- `review`: structured finality evidence present
- `blocked`: waiting for user input or tool access
- `done`: all checklist items terminal or goal inactive

## Evidence Requirements for Completion

The judge requires **concrete evidence** for completion:
- Claimed files must have paths (preferably verified with file_exists)
- Claimed URLs must be reachable (preferably verified with http_status)
- Claimed counts must be reconcilable
- Test claims must include pass/fail output
- "Done" without evidence is not completion

## Development Workflow for Goal System Changes

1. **Explore**: Read goals.py, test file, and architecture docs
2. **Plan**: Identify the specific change, its scope, and affected components
3. **Implement**: Make the smallest coherent change. Preserve all prior behavior.
4. **Test**: Run the full test suite (6 test files). Add targeted tests for new code.
5. **Self-audit**: Verify invariants:
   - No shell/terminal/run_command tools added
   - No auto-completion from evidence
   - No auto-verification outside judge loop
   - Sensitive data redacted
   - Old JSON compatibility preserved
   - All prior milestones not regressed
6. **Package**: Generate report + zip with full files, diffs, and test results

## What Uses What

**Core (stays in goals.py):**
- GoalState lifecycle and persistence
- Checklist completion authority (judge only)
- User override provenance
- Re-decomposition with safe merge
- Judge evaluation and pending_reasons
- Evaluation routing and work phase inference
- Verifier policy and tool schemas
- Event/audit logging
- Prompt assembly for judge

**Plugin/Hook (optional observation):**
- Goal event notifications (future: goal:set, goal:done, goal:judge_called)
- Observability/export of routing decisions
- Post-evaluation metrics

**Skill/Context File:**
- This operating protocol
- Project-specific goal workflows
- Development guidelines

**Not Used:**
- Shell hooks for judge verification
- MCP for core goal logic
- Prompt-builder internals for goal-specific rules
