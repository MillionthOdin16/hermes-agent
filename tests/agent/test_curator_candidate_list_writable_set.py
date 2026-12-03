"""The curator's candidate list must agree with the WRITE GUARD.

Measured 2026-12-03 (48 h archive-aware window, 190 failures):
  * the background curator pass of 2026-12-02 paid 58 ownership/pinned
    refusals in ONE session -- 30 percent of every tool failure in the window;
  * the candidate list it was given rendered 32 rows of which 28 were PINNED
    -- 87.5 percent guaranteed refusals -- while the writable set was 4;
  * the prompt simultaneously demanded ">= 10 archives", i.e. 2.5x more
    archives than the writable set could ever supply, so the model was pushed
    off-list to find targets.

The list is therefore now rendered WITH the guard's own verdict, and the
numeric quota is gone.

These tests assert the CONTRACT, not the implementation:
  * every name the list calls writable is ACCEPTED by the real guard;
  * every name the real guard refuses is NOT called writable;
  * the prompt states the population boundary and carries no numeric quota.

NEGATIVE CONTROL: test_pre_fix_list_violates_the_agreement_property
re-renders the list the way the pre-fix code did (no guard filtering) and
asserts the agreement property is VIOLATED -- so the test cannot pass for the
wrong reason if the fix is reverted.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest


@pytest.fixture
def curator_env(tmp_path, monkeypatch):
    """Isolated HERMES_HOME + freshly reloaded curator + skill_usage modules.

    Same shape as the fixture in tests/agent/test_curator.py: the suite
    sandboxes HERMES_HOME, so the test must build its own skills tree.
    """
    home = tmp_path / ".hermes"
    skills_dir = home / "skills"
    skills_dir.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(home))

    import tools.skill_usage as usage

    importlib.reload(usage)
    import agent.curator as curator

    importlib.reload(curator)
    monkeypatch.setattr(curator, "_load_config", lambda: {})
    monkeypatch.setattr(usage, "_prune_builtins_enabled", lambda: False)
    monkeypatch.setattr(curator, "_cron_referenced_skills", lambda: set())
    yield {"home": home, "skills": skills_dir, "curator": curator, "usage": usage}


def _write_skill(skills_dir: Path, name: str, pinned: bool = False, managed: bool = True):
    d = skills_dir / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        "---\nname: %s\ndescription: x\n---\n" % name, encoding="utf-8"
    )
    return d


def _seed(curator_env):
    """Three agent-created skills: one writable, one PINNED, one USER-OWNED."""
    skills = curator_env["skills"]
    usage = curator_env["usage"]
    for name in ("writable-one", "pinned-one", "user-owned-one"):
        _write_skill(skills, name)
    data = usage.load_usage()
    data["writable-one"] = {"created_by": "agent"}
    data["pinned-one"] = {"created_by": "agent", "pinned": True}
    data["user-owned-one"] = {"created_by": None}
    usage.save_usage(data)
    return skills


def _guard_verdict(name, usage):
    """Ask the REAL guard. Never re-declare the policy (see skill-audit)."""
    from tools import skill_manager_guards as guards
    from tools.skill_provenance import (
        BACKGROUND_REVIEW,
        reset_current_write_origin,
        set_current_write_origin,
    )

    skill_dir = usage._find_skill_dir(name)
    if skill_dir is None:
        return "NO_DIR"
    token = set_current_write_origin(BACKGROUND_REVIEW)
    try:
        refusal = guards._background_review_write_guard(name, skill_dir, "delete")
    finally:
        reset_current_write_origin(token)
    if refusal is None:
        return "ACCEPT"
    msg = refusal.get("message") or refusal.get("error") or ""
    if "pinned skill" in msg:
        return "REFUSE:pinned"
    if "not curator-managed" in msg:
        return "REFUSE:not_curator_managed"
    if "external_dirs" in msg:
        return "REFUSE:external_dirs"
    return "REFUSE:other"


def _parse_list(text):
    """Return (all_rows, writable_rows) parsed from a rendered candidate list."""
    all_rows, writable = [], []
    in_writable = False
    for line in text.splitlines():
        if line.startswith("WRITABLE in this pass"):
            in_writable = True
            continue
        if in_writable and line.startswith("Every other row above"):
            in_writable = False
            continue
        m = re.match(r"^- ([A-Za-z0-9._\-/]+)(?:\s|$)", line)
        if not m:
            continue
        name = m.group(1)
        all_rows.append(name)
        if in_writable:
            writable.append(name)
    return all_rows, writable


def test_list_has_a_writable_block(curator_env):
    _seed(curator_env)
    rendered = curator_env["curator"]._render_candidate_list()
    all_rows, writable = _parse_list(rendered)
    assert all_rows, "the candidate list rendered no rows at all"
    assert writable, "the candidate list rendered no WRITABLE block"
    assert "WRITABLE in this pass" in rendered


def test_every_writable_row_is_accepted_by_the_real_guard(curator_env):
    _seed(curator_env)
    usage = curator_env["usage"]
    rendered = curator_env["curator"]._render_candidate_list()
    _, writable = _parse_list(rendered)
    assert writable, "no writable rows to check"
    for name in writable:
        verdict = _guard_verdict(name, usage)
        assert verdict == "ACCEPT", (
            "%r is advertised as writable but the real guard says %r"
            % (name, verdict)
        )


def test_no_refused_row_is_advertised_as_writable(curator_env):
    _seed(curator_env)
    usage = curator_env["usage"]
    rendered = curator_env["curator"]._render_candidate_list()
    all_rows, writable = _parse_list(rendered)
    wset = set(writable)
    refused = []
    for name in all_rows:
        verdict = _guard_verdict(name, usage)
        if verdict.startswith("REFUSE") and name in wset:
            refused.append((name, verdict))
    assert not refused, (
        "the list advertises guard-refused skills as writable: %r" % (refused,)
    )


def test_pinned_and_user_owned_rows_are_not_writable(curator_env):
    """The two refusal shapes that dominated the 2026-12-02 pass."""
    _seed(curator_env)
    rendered = curator_env["curator"]._render_candidate_list()
    _, writable = _parse_list(rendered)
    assert "pinned-one" not in writable
    assert "user-owned-one" not in writable
    assert "writable-one" in writable


def test_writable_block_is_a_subset_of_the_rows(curator_env):
    _seed(curator_env)
    rendered = curator_env["curator"]._render_candidate_list()
    all_rows, writable = _parse_list(rendered)
    assert set(writable) <= set(all_rows)


def test_prompt_states_the_population_boundary():
    from agent import curator as curator_mod

    prompt = curator_mod.CURATOR_REVIEW_PROMPT
    assert "ONLY population you may WRITE" in prompt, (
        "the prompt still describes the candidate list as a filter over "
        "bundled/external skills rather than a boundary on writes"
    )


def test_prompt_carries_no_numeric_archive_quota():
    from agent import curator as curator_mod

    prompt = curator_mod.CURATOR_REVIEW_PROMPT
    assert "fewer than 10 archives" not in prompt, (
        "the prompt still demands a fixed number of archives; when the "
        "writable set is smaller than the quota the model is pushed off-list"
    )
    assert not re.search(r"fewer than \d+ archives", prompt), (
        "a numeric archive quota is still present in the prompt"
    )


def test_prompt_carries_the_adopt_escape_hatch():
    from agent import curator as curator_mod

    assert "curator adopt <name>" in curator_mod.CURATOR_REVIEW_PROMPT


# ---------------------------------------------------------------- negative control


def test_pre_fix_list_violates_the_agreement_property(curator_env):
    """NEGATIVE CONTROL.

    Re-render the list the PRE-FIX way -- every eligible row, no guard
    filtering -- and assert the agreement property is VIOLATED. If this test
    ever passes, the control is broken; if it fails after a revert of the
    fix, the suite is not testing what it claims.
    """
    _seed(curator_env)
    usage = curator_env["usage"]
    from agent.skill_utils import get_disabled_skill_names

    disabled = get_disabled_skill_names()
    rows = [
        r
        for r in usage.curated_report()
        if not usage.is_bundled(r["name"]) and r["name"] not in disabled
    ]
    pre_fix_rows = [r["name"] for r in rows]
    assert pre_fix_rows, "the pre-fix list was empty; the control cannot detect a revert"

    # the pre-fix list had NO writable block -> every row was implicitly writable
    violated = [n for n in pre_fix_rows if _guard_verdict(n, usage).startswith("REFUSE")]
    assert violated, (
        "negative control failed: the pre-fix list produced no guard-refused "
        "rows, so this control cannot detect a revert of the fix"
    )
