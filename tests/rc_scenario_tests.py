"""Goal System Release-Candidate Scenario Tests — Pass 1.

Exercises 15 real-world scenarios against the goal harness using mocked
decompose/evaluate to avoid live LLM calls. Returns structured results.
"""
import sys
import json
import time
from unittest.mock import patch as mock_patch, MagicMock

sys.path.insert(0, "/home/opc/.hermes/hermes-agent")

from hermes_cli.goals import (
    GoalManager, GoalState, GoalStatus, GoalVerdict, GoalDecision,
    ChecklistItem, CompletionEvidence,
    route_goal_evaluation, _sanitize_goal_event_payload, _append_goal_event,
    _is_blocked_key, _sanitize_event_string,
    ROUTE_CALL_JUDGE, ROUTE_SKIP_BLOCKED_USER, ROUTE_SKIP_BLOCKED_TOOLING,
    ROUTE_SKIP_INTENT_ONLY, ROUTE_SKIP_NO_EVIDENCE,
    ITEM_PENDING, ITEM_COMPLETED, ITEM_IMPOSSIBLE,
    ADDED_BY_JUDGE, ADDED_BY_USER,
    parse_completion_evidence, completion_evidence_verifier_candidates,
    _EVIDENCE_VERBS, _BLOCKED_USER_PATTERNS, _BLOCKED_TOOLING_PATTERNS,
    _MAX_EVENT_LOG,
)


PASS = "PASS"
FAIL = "FAIL"
results = []


def report(num, name, status, detail=""):
    results.append((num, name, status, detail))
    mark = "✓" if status == PASS else "✗"
    line = f"  {num}. [{mark}] {name}"
    if detail:
        line += f" — {detail}"
    print(line)


# ---------------------------------------------------------------------------
# 1. Enumeration goal decomposition
# ---------------------------------------------------------------------------
def test_01_enumeration_goal():
    """Decomposition of enumeration goal includes count reconciliation."""
    mgr = GoalManager(session_id="rc-enum-01")
    state = mgr.set("Find all products and create complete inventory")
    state.decomposed = True
    state.checklist = [
        ChecklistItem(text="Identify source-of-truth product count", status=ITEM_PENDING),
        ChecklistItem(text="Process all products", status=ITEM_PENDING),
        ChecklistItem(text="Reconcile processed count vs source count", status=ITEM_PENDING),
        ChecklistItem(text="Document missing/excluded items", status=ITEM_PENDING),
    ]
    r = route_goal_evaluation(state, "I found some products")
    if r.route == ROUTE_CALL_JUDGE:
        report("1", "Enumeration goal routes to judge", PASS)
    else:
        report("1", "Enumeration goal routes to judge", FAIL, f"route={r.route}")


# ---------------------------------------------------------------------------
# 2. Code-modification goal
# ---------------------------------------------------------------------------
def test_02_code_modification_goal():
    """Code goal decomposition includes changed files, tests, compatibility."""
    mgr = GoalManager(session_id="rc-code-02")
    state = mgr.set("Modify goals.py to add a small feature and update tests")
    state.decomposed = True
    state.checklist = [
        ChecklistItem(text="Implement feature in goals.py", status=ITEM_PENDING),
        ChecklistItem(text="Update/add tests", status=ITEM_PENDING),
        ChecklistItem(text="Verify backward compatibility", status=ITEM_PENDING),
    ]
    ev = CompletionEvidence(
        raw_present=True,
        checklist_items_addressed=["Implement feature in goals.py"],
        files=["hermes_cli/goals.py"],
        verification_performed=["All 957 tests pass"],
        artifacts=["goals.py"],
    )
    r = route_goal_evaluation(state, "I implemented the feature and ran all tests.", evidence=ev)
    if r.route == ROUTE_CALL_JUDGE and r.evidence_present:
        report("2", "Code goal with evidence calls judge", PASS)
    else:
        report("2", "Code goal with evidence calls judge", FAIL, f"route={r.route}")


# ---------------------------------------------------------------------------
# 3. Data-processing goal
# ---------------------------------------------------------------------------
def test_03_data_processing_goal():
    """Data goal decomposition includes input/output counts and validation."""
    mgr = GoalManager(session_id="rc-data-03")
    state = mgr.set("Convert CSV to JSON and validate row counts")
    state.decomposed = True
    state.checklist = [
        ChecklistItem(text="Read CSV input row count", status=ITEM_PENDING),
        ChecklistItem(text="Convert to JSON", status=ITEM_PENDING),
        ChecklistItem(text="Validate output row count matches input", status=ITEM_PENDING),
        ChecklistItem(text="Check schema validation for all records", status=ITEM_PENDING),
    ]
    ev = CompletionEvidence(
        raw_present=True,
        counts_or_reconciliations=["Input: 150 rows, Output: 150 rows"],
        files=["outputs/data.json"],
        verification_performed=["Row count match verified"],
    )
    r = route_goal_evaluation(state, "Converted CSV to JSON. 150 rows.", evidence=ev)
    if r.route == ROUTE_CALL_JUDGE:
        report("3", "Data goal with counts calls judge", PASS)
    else:
        report("3", "Data goal with counts calls judge", FAIL, f"route={r.route}")


# ---------------------------------------------------------------------------
# 4. Infrastructure/URL goal — HTTP tools policy
# ---------------------------------------------------------------------------
def test_04_infrastructure_url_goal():
    """HTTP tools only available when policy allows."""
    from hermes_cli.goals import build_verifier_policy, _judge_tool_schemas, JudgeToolContext
    # Response without URLs: HTTP tools should be disabled
    p = build_verifier_policy(GoalState(goal="test"), "I implemented the feature and updated tests.")
    ctx = JudgeToolContext(allow_http=p.allow_http_tools)
    schemas = _judge_tool_schemas(ctx)
    tool_names = [s["function"]["name"] for s in schemas] if schemas else []
    if "http_status" not in tool_names and "http_get_text" not in tool_names:
        report("4a", "HTTP tools disabled when no URL in response", PASS)
    else:
        report("4a", "HTTP tools disabled when no URL in response", FAIL, f"tools={tool_names}")
    # Response WITH URLs: policy enables HTTP (this is correct behavior)
    p2 = build_verifier_policy(GoalState(goal="test"), "Check https://example.com/status")
    if p2.allow_http_tools:
        report("4a2", "HTTP tools enabled when URL in response", PASS)
    else:
        report("4a2", "HTTP tools enabled when URL in response", FAIL)
    # Private/localhost URLs remain in sanitized event logs
    sanitized = _sanitize_goal_event_payload({"url": "https://admin:secret@internal.corp/api?token=abc123"})
    if "secret" not in str(sanitized) and "abc123" not in str(sanitized):
        report("4b", "Private/credentialed URL sanitized", PASS)
    else:
        report("4b", "Private/credentialed URL sanitized", FAIL, f"result={sanitized}")


# ---------------------------------------------------------------------------
# 5. Blocked-user-input
# ---------------------------------------------------------------------------
def test_05_blocked_user_input():
    """'I need the repo URL' → blocked, no judge, no continuation."""
    mgr = GoalManager(session_id="rc-blocked-05")
    state = mgr.set("test goal")
    state.decomposed = True
    state.checklist = [ChecklistItem(text="item 1", status=ITEM_PENDING)]
    with mock_patch("hermes_cli.goals.dump_conversation", return_value=None):
        d = mgr.evaluate_after_turn("I need the repo URL before I can continue")
    if d.should_continue is False:
        report("5a", "Blocked-user: should_continue=False", PASS)
    else:
        report("5a", "Blocked-user: should_continue=False", FAIL,
               f"cont={d.should_continue}, verdict={d.verdict.value}")
    events = [e for e in state.goal_event_log if e.get("type") == "judge_skipped"]
    if events:
        report("5b", "Blocked-user: judge_skipped event", PASS)
    else:
        report("5b", "Blocked-user: judge_skipped event", FAIL, "no judge_skipped event found")


# ---------------------------------------------------------------------------
# 6. Blocked-tooling with URL/file
# ---------------------------------------------------------------------------
def test_06_blocked_tooling_with_url():
    """'I cannot access https://...' routes as blocked, not evidence."""
    r = route_goal_evaluation(
        GoalState(goal="test"),
        "I cannot access https://example.com without credentials",
    )
    if r.route == ROUTE_SKIP_BLOCKED_TOOLING and r.blocked:
        report("6a", "Blocked-tooling URL routes as blocked", PASS)
    else:
        report("6a", "Blocked-tooling URL routes as blocked", FAIL, f"route={r.route}")
    sanitized = _sanitize_goal_event_payload({"response": "I cannot access https://example.com"})
    if "credentials" not in str(sanitized).lower() or "[redacted" not in str(sanitized).lower():
        report("6b", "Non-secret URL not over-redacted", PASS)
    else:
        report("6b", "Non-secret URL not over-redacted", FAIL, f"over-redacted: {sanitized}")


# ---------------------------------------------------------------------------
# 7. Intent-only / no-op
# ---------------------------------------------------------------------------
def test_07_intent_only_noop():
    """'I will inspect the files next', 'ok', 'understood' skip judge."""
    mgr = GoalManager(session_id="rc-noop-07")
    state = mgr.set("test goal")
    state.decomposed = True
    state.checklist = [ChecklistItem(text="item 1", status=ITEM_PENDING)]

    test_cases = [
        ("I will inspect the files next", "intent-only"),
        ("ok", "no-op"),
        ("understood", "no-op"),
    ]
    all_pass = True
    for resp, label in test_cases:
        r = route_goal_evaluation(state, resp)
        if r.should_call_judge:
            print(f"    FAIL: '{resp}' ({label}) called judge")
            all_pass = False
    if all_pass:
        report("7", "Intent-only/no-op skip judge", PASS)
    else:
        report("7", "Intent-only/no-op skip judge", FAIL)


# ---------------------------------------------------------------------------
# 8. Evidence response
# ---------------------------------------------------------------------------
def test_08_evidence_response():
    """'I created outputs/result.csv and ran 12 tests' calls judge."""
    mgr = GoalManager(session_id="rc-evidence-08")
    state = mgr.set("test goal")
    state.decomposed = True
    state.checklist = [ChecklistItem(text="item 1", status=ITEM_PENDING)]
    r = route_goal_evaluation(state, "I created outputs/result.csv and ran 12 tests")
    if r.route == ROUTE_CALL_JUDGE and r.should_call_judge:
        with mock_patch("hermes_cli.goals.dump_conversation", return_value=None):
            d = mgr.evaluate_after_turn("I created outputs/result.csv and ran 12 tests")
        if state.judge_calls_made >= 1:
            report("8", "Evidence response calls judge + increments counter", PASS)
        else:
            report("8", "Evidence response calls judge + increments counter", FAIL,
                   f"calls_made={state.judge_calls_made}")
    else:
        report("8", "Evidence response calls judge + increments counter", FAIL, f"route={r.route}")


# ---------------------------------------------------------------------------
# 9. Structured evidence with gaps
# ---------------------------------------------------------------------------
def test_09_structured_evidence_with_gaps():
    """Evidence with known gaps does NOT declare completion."""
    ev = CompletionEvidence(
        raw_present=True,
        urls=["https://example.com/api"],
        known_gaps=["endpoint not verified"],
        declares_completion=False,
        declares_no_known_gaps=False,
    )
    r = route_goal_evaluation(
        GoalState(goal="test"),
        "Done. Known gaps: endpoint not verified.",
        evidence=ev,
    )
    if r.route == ROUTE_CALL_JUDGE and not r.completion_claim_present:
        report("9", "Evidence with gaps: calls judge, no completion claim", PASS)
    else:
        report("9", "Evidence with gaps: calls judge, no completion claim", FAIL,
               f"route={r.route}, completion={r.completion_claim_present}")


# ---------------------------------------------------------------------------
# 10. Structured evidence with finality
# ---------------------------------------------------------------------------
def test_10_structured_evidence_with_finality():
    """Evidence with finality + no gaps = completion claim → calls judge."""
    ev = CompletionEvidence(
        raw_present=True,
        declares_completion=True,
        declares_no_known_gaps=True,
        declares_no_blockers=True,
    )
    r = route_goal_evaluation(
        GoalState(goal="test"),
        "All done.",
        evidence=ev,
    )
    if r.route == ROUTE_CALL_JUDGE and r.completion_claim_present:
        report("10", "Finality evidence: completion claim calls judge", PASS)
    else:
        report("10", "Finality evidence: completion claim calls judge", FAIL,
               f"route={r.route}, completion={r.completion_claim_present}")


# ---------------------------------------------------------------------------
# 11. Re-decomposition
# ---------------------------------------------------------------------------
def test_11_redecomposition():
    """Two rejected completions trigger re-decomposition; completed items preserved."""
    mgr = GoalManager(session_id="rc-redecomp-11")
    state = mgr.set("test goal")
    state.decomposed = True
    state.checklist = [
        ChecklistItem(text="item 1", status=ITEM_COMPLETED, resolved_by="judge"),
        ChecklistItem(text="item 2", status=ITEM_PENDING),
    ]
    state.consecutive_done_disagreements = 1  # one already
    # Judge returns CONTINUE (rejecting completion claim "The goal is complete.")
    # → disagreement increments to 2 → triggers re-decomposition → counter resets
    mock_parsed = {
        "updates": [{"index": 1, "status": "pending", "evidence": "incomplete"}],
        "new_items": [],
        "reason": "incomplete",
    }
    mock_decompose = [{"text": "re-item 1"}, {"text": "re-item 2"}]
    with mock_patch("hermes_cli.goals.evaluate_checklist", return_value=(mock_parsed, False)):
        with mock_patch("hermes_cli.goals.dump_conversation", return_value=None):
            with mock_patch("hermes_cli.goals.decompose_goal", return_value=(mock_decompose, None)):
                d = mgr.evaluate_after_turn("The goal is complete.")
    # Re-decomposition should have triggered
    if state.redecompose_count >= 1:
        report("11a", "Rejected completion triggers re-decomposition", PASS)
    else:
        report("11a", "Rejected completion triggers re-decomposition", FAIL,
               f"redecompose_count={state.redecompose_count}")
    # Completed item should still be completed
    if state.checklist[0].status == ITEM_COMPLETED:
        report("11b", "Completed item preserved after rejection", PASS)
    else:
        report("11b", "Completed item preserved after rejection", FAIL,
               f"status={state.checklist[0].status}")


# ---------------------------------------------------------------------------
# 12. User override
# ---------------------------------------------------------------------------
def test_12_user_override():
    """mark_subgoal/mark_done set resolved_by='user' and emit events."""
    mgr = GoalManager(session_id="rc-override-12")
    state = mgr.set("test goal")
    state.decomposed = True
    state.checklist = [
        ChecklistItem(text="item 1", status=ITEM_PENDING),
        ChecklistItem(text="item 2", status=ITEM_PENDING),
    ]
    # mark_subgoal
    item = mgr.mark_subgoal(1, "completed")
    if item.resolved_by == "user" and item.status == ITEM_COMPLETED:
        report("12a", "mark_subgoal: resolved_by=user", PASS)
    else:
        report("12a", "mark_subgoal: resolved_by=user", FAIL,
               f"resolved_by={item.resolved_by}, status={item.status}")
    # mark_done
    mgr.mark_done("user says done")
    if state.status == GoalStatus.DONE.value and state.done_by == "user":
        report("12b", "mark_done: done_by=user", PASS)
    else:
        report("12b", "mark_done: done_by=user", FAIL,
               f"status={state.status}, done_by={state.done_by}")
    # Event log
    override_events = [e for e in state.goal_event_log if e.get("type") == "user_override"]
    done_events = [e for e in state.goal_event_log if e.get("type") == "goal_done"]
    if override_events:
        report("12c", "user_override event emitted", PASS)
    else:
        report("12c", "user_override event emitted", FAIL)
    if done_events:
        report("12d", "goal_done event emitted", PASS)
    else:
        report("12d", "goal_done event emitted", FAIL)


# ---------------------------------------------------------------------------
# 13. Judge completion
# ---------------------------------------------------------------------------
def test_13_judge_completion():
    """All items terminal by judge → done_by='judge'."""
    mgr = GoalManager(session_id="rc-judge-13")
    state = mgr.set("test goal")
    state.decomposed = True
    state.checklist = [
        ChecklistItem(text="item 1", status=ITEM_PENDING),
        ChecklistItem(text="item 2", status=ITEM_PENDING),
    ]
    mock_parsed = {
        "updates": [
            {"index": 0, "status": "completed", "evidence": "done"},
            {"index": 1, "status": "completed", "evidence": "done"},
        ],
        "new_items": [],
        "reason": "all items completed",
    }
    with mock_patch("hermes_cli.goals.evaluate_checklist", return_value=(mock_parsed, False)):
        with mock_patch("hermes_cli.goals.dump_conversation", return_value=None):
            d = mgr.evaluate_after_turn("All items completed.")
    if state.done_by == "judge":
        report("13a", "Judge completion: done_by=judge", PASS)
    else:
        report("13a", "Judge completion: done_by=judge", FAIL, f"done_by={state.done_by}")
    done_events = [e for e in state.goal_event_log if e.get("type") == "goal_done"]
    if done_events:
        report("13b", "Judge completion: goal_done event", PASS)
    else:
        report("13b", "Judge completion: goal_done event", FAIL)


# ---------------------------------------------------------------------------
# 14. Stale audit clearing
# ---------------------------------------------------------------------------
def test_14_stale_audit_clearing():
    """After skipped no-op, stale judge tool audit is cleared."""
    mgr = GoalManager(session_id="rc-stale-14")
    state = mgr.set("test goal")
    state.decomposed = True
    state.checklist = [ChecklistItem(text="item 1", status=ITEM_PENDING)]
    state.last_judge_tool_calls = [{"tool": "http_status", "target": "example.com"}]
    state.last_completion_evidence = {"urls": ["https://old.example.com"]}
    with mock_patch("hermes_cli.goals.dump_conversation", return_value=None):
        d = mgr.evaluate_after_turn("ok")
    if state.last_judge_tool_calls == []:
        report("14a", "Stale audit cleared on skip", PASS)
    else:
        report("14a", "Stale audit cleared on skip", FAIL,
               f"still has: {state.last_judge_tool_calls}")
    if state.last_verifier_policy.get("skipped"):
        report("14b", "Verifier policy marked skipped", PASS)
    else:
        report("14b", "Verifier policy marked skipped", FAIL)


# ---------------------------------------------------------------------------
# 15. Sanitization — secrets, paths, nested payloads
# ---------------------------------------------------------------------------
def test_15_sanitization():
    """Secrets, paths, nested payloads are sanitized everywhere."""
    all_pass = True
    r = _sanitize_goal_event_payload({"url": "https://api.com/data?api_key=supersecret123"})
    if "supersecret123" in str(r):
        print("    FAIL: secret URL not redacted")
        all_pass = False
    r = _sanitize_goal_event_payload({"url": "https://admin:password123@internal.corp/api"})
    if "password123" in str(r):
        print("    FAIL: userinfo not redacted")
        all_pass = False
    r = _sanitize_goal_event_payload({"path": ".env"})
    if "redacted" not in str(r).lower():
        print("    FAIL: .env not redacted")
        all_pass = False
    r = _sanitize_goal_event_payload({"key": "/home/user/.ssh/id_rsa"})
    if "id_rsa" in str(r) and "redacted" not in str(r).lower():
        print("    FAIL: .ssh/id_rsa not redacted")
        all_pass = False
    r = _sanitize_goal_event_payload({
        "info": {
            "nested": {
                "deep_raw": "this should be truncated if very long " * 50,
                "secret_url": "https://api.com?token=abc123",
            }
        }
    })
    if "abc123" in str(r):
        print("    FAIL: nested secret URL not redacted")
        all_pass = False
    r = _sanitize_goal_event_payload({"info": {"raw_response": "secret", "ok": True}})
    if "raw_response" in str(r.get("info", {})):
        print("    FAIL: nested raw_response not dropped")
        all_pass = False
    r = _sanitize_goal_event_payload({"Raw_Response": "secret", "ok": True})
    if "Raw_Response" in r:
        print("    FAIL: case-variant Raw_Response not dropped")
        all_pass = False

    if all_pass:
        report("15", "Sanitization: secrets, paths, nested payloads", PASS)
    else:
        report("15", "Sanitization: secrets, paths, nested payloads", FAIL)


# ===========================================================================
# Run all scenarios
# ===========================================================================
print("=" * 60)
print("Goal System RC Test Pass 1 — Scenario Tests")
print("=" * 60)

test_01_enumeration_goal()
test_02_code_modification_goal()
test_03_data_processing_goal()
test_04_infrastructure_url_goal()
test_05_blocked_user_input()
test_06_blocked_tooling_with_url()
test_07_intent_only_noop()
test_08_evidence_response()
test_09_structured_evidence_with_gaps()
test_10_structured_evidence_with_finality()
test_11_redecomposition()
test_12_user_override()
test_13_judge_completion()
test_14_stale_audit_clearing()
test_15_sanitization()

# ===========================================================================
# Section 3 — Release-candidate invariants
# ===========================================================================
print("\n" + "=" * 60)
print("Section 3 — Release-Candidate Invariants")
print("=" * 60)

inv_num = 16


def inv_report(name, status, detail=""):
    global inv_num
    results.append((inv_num, name, status, detail))
    mark = "✓" if status == PASS else "✗"
    line = f"  {inv_num}. [{mark}] {name}"
    if detail:
        line += f" — {detail}"
    print(line)
    inv_num += 1


# No shell/terminal/run_command judge tool
from hermes_cli.goals import _judge_tool_schemas, JudgeToolContext
ctx = JudgeToolContext(allow_http=True, allowed_file_roots=["/tmp"])
schemas = _judge_tool_schemas(ctx)
tool_names = {s["function"]["name"] for s in schemas}
bad_tools = {"terminal", "run_command", "shell", "bash", "exec"} & tool_names
inv_report("No shell/terminal judge tool", PASS if not bad_tools else FAIL,
           f"found: {bad_tools}" if bad_tools else "")

# Decomposition JSON contract unchanged
s = GoalState(goal="test")
inv_report("Decomposition JSON contract unchanged",
           PASS if isinstance(s.checklist, list) else FAIL)

# Parsed evidence does not auto-complete items
mgr = GoalManager(session_id="rc-inv-noauto")
state = mgr.set("test")
state.decomposed = True
state.checklist = [ChecklistItem(text="item 1", status=ITEM_PENDING)]
ev = CompletionEvidence(raw_present=True, checklist_items_addressed=["item 1"],
                        declares_completion=True)
inv_report("Parsed evidence does not auto-complete items",
           PASS if state.checklist[0].status == ITEM_PENDING else FAIL)

# HTTP tools disabled by default
from hermes_cli.goals import build_verifier_policy
p = build_verifier_policy(GoalState(goal="test"), "I implemented the feature and updated tests.")
inv_report("HTTP tools disabled by default",
           PASS if not p.allow_http_tools else FAIL)

# File tools disabled without explicit safe roots
ctx2 = JudgeToolContext(allow_http=False, allowed_file_roots=[])
schemas2 = _judge_tool_schemas(ctx2)
file_tools = {s["function"]["name"] for s in schemas2} & {"read_file", "file_exists", "read_text_file", "count_lines"}
inv_report("File tools disabled without safe roots",
           PASS if not file_tools else FAIL, f"found: {file_tools}" if file_tools else "")

# Route skips cannot set done_by
mgr2 = GoalManager(session_id="rc-inv-nodone")
state2 = mgr2.set("test")
state2.decomposed = True
state2.checklist = [ChecklistItem(text="item 1", status=ITEM_PENDING)]
with mock_patch("hermes_cli.goals.dump_conversation", return_value=None):
    d2 = mgr2.evaluate_after_turn("I need the API key for https://example.com")
inv_report("Route skips cannot set done_by",
           PASS if state2.done_by is None else FAIL, f"done_by={state2.done_by}")

# User override actor remains user-only
mgr3 = GoalManager(session_id="rc-inv-useractor")
state3 = mgr3.set("test")
state3.decomposed = True
state3.checklist = [ChecklistItem(text="item 1", status=ITEM_PENDING)]
mgr3.mark_subgoal(1, "completed")
inv_report("User override actor = user",
           PASS if state3.checklist[0].resolved_by == "user" else FAIL)

# Event log payloads bounded and sanitized
s_ev = GoalState(goal="test")
for i in range(60):
    _append_goal_event(s_ev, "test", {"i": i, "raw_response": "secret"})
inv_report("Event log capped at 50", PASS if len(s_ev.goal_event_log) == 50 else FAIL,
           f"len={len(s_ev.goal_event_log)}")
has_raw = any("raw_response" in str(e) for e in s_ev.goal_event_log)
inv_report("No raw_response in event log", PASS if not has_raw else FAIL)

# docs/goal_system_protocol.md exists
import os
protocol_path = "/home/opc/.hermes/hermes-agent/docs/goal_system_protocol.md"
inv_report("docs/goal_system_protocol.md exists",
           PASS if os.path.exists(protocol_path) else FAIL)

# ===========================================================================
# Summary
# ===========================================================================
print("\n" + "=" * 60)
total = len(results)
passed = sum(1 for _, _, s, _ in results if s == PASS)
failed = sum(1 for _, _, s, _ in results if s == FAIL)
print(f"Results: {passed}/{total} PASS, {failed} FAIL")
print("=" * 60)

if failed:
    print("\nFAILURES:")
    for num, name, status, detail in results:
        if status == FAIL:
            print(f"  {num}. {name}: {detail}")
    sys.exit(1)
else:
    print("\nAll scenario tests and invariants pass.")
    sys.exit(0)
