"""Evidence ledger operations, item evidence mapping, and authority determination.

Extracted from goals.py to reduce monolith size. Contains functions for:
- Ledger entry creation and deduplication
- Evidence authority classification
- Evidence population from various sources (messages, files, tool output)
- Completion evidence block parsing
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from hermes_cli.goal_core.routing import (
    _COMPLETION_CLAIM_PATTERNS,
    _COMPLETION_NEGATION_PATTERNS,
)

# Re-export service serialization helpers for use by goal_service
from hermes_cli.goal_core.service_serialization import (
    bounded_str as _bounded_str,
)

# Evidence ledger constants (mirrored from goals.py)
_EVIDENCE_LIST_CAP = 20
_EVIDENCE_LEDGER_CAP = 50
_EVIDENCE_STRING_CAP = 2000
_MAX_ARTIFACT_PATHS = 10
_MAX_ITEM_IDS = 20
_ITEM_EVIDENCE_PER_ITEM = 10
_MAX_ITEM_EVIDENCE_ITEMS = 100


# ─────────────────────────────────────────────────────────────────────────────
# Authority classification
# ─────────────────────────────────────────────────────────────────────────────


AUTHORITATIVE_SOURCES = frozenset({"tool_output", "verifier"})


def classify_evidence_authority(source: str) -> bool:
    """Return True if the evidence source is authoritative.

    Authoritative sources are those the judge can trust directly:
    - tool_output: Direct execution results
    - verifier: Explicit verification tools

    Non-authoritative (informational only):
    - plugin, hook, skill, subagent, mcp
    """
    return str(source or "").strip().lower() in AUTHORITATIVE_SOURCES


def format_evidence_source_badge(source: str) -> str:
    """Format source for display badge."""
    source = str(source or "unknown").strip().lower()
    if source in AUTHORITATIVE_SOURCES:
        return "authoritative"
    return "non-authoritative"


# ─────────────────────────────────────────────────────────────────────────────
# Ledger entry operations
# ─────────────────────────────────────────────────────────────────────────────


def _normalize_ledger_value(value: Any) -> str:
    """Normalize a ledger field value to string, bounded."""
    if value is None:
        return ""
    return _bounded_str(str(value), _EVIDENCE_STRING_CAP)


def _sanitize_ledger_artifact_paths(paths: List[Any]) -> List[str]:
    """Sanitize and bound artifact paths list."""
    if not paths:
        return []
    result = []
    for p in paths:
        path_str = str(p or "").strip()
        if path_str and len(path_str) <= 240:
            result.append(path_str)
        if len(result) >= _MAX_ARTIFACT_PATHS:
            break
    return result


def _evidence_ledger_dedupe_key(entry: Any) -> str:
    """Generate a deduplication key for a ledger entry.

    Combines source + evidence_type + summary to detect duplicates.
    """
    source = str(getattr(entry, "source", "") or "").lower()
    etype = str(getattr(entry, "evidence_type", "") or "").lower()
    summary = str(getattr(entry, "summary", "") or "")[:100].lower()
    return f"{source}:{etype}:{summary}"


def ledger_dedupe_check(existing: List[Any], new_entry: Any) -> bool:
    """Return True if new_entry is a duplicate of an existing entry."""
    if not existing:
        return False
    new_key = _evidence_ledger_dedupe_key(new_entry)
    for entry in existing:
        if _evidence_ledger_dedupe_key(entry) == new_key:
            return True
    return False


def create_ledger_entry(
    source: str,
    evidence_type: str,
    summary: str,
    *,
    status: str = "unknown",
    command: str = "",
    result_summary: str = "",
    artifact_paths: Optional[List[str]] = None,
    item_ids: Optional[List[str]] = None,
    authoritative: Optional[bool] = None,
    created_at: Optional[float] = None,
) -> Dict[str, Any]:
    """Create a sanitized ledger entry dict.

    Returns a dict suitable for appending to GoalState.evidence_ledger.
    """
    if authoritative is None:
        authoritative = classify_evidence_authority(source)

    return {
        "created_at": float(created_at or time.time()),
        "source": _normalize_ledger_value(source),
        "evidence_type": _normalize_ledger_value(evidence_type),
        "summary": _normalize_ledger_value(summary),
        "status": _normalize_ledger_value(status),
        "command": _normalize_ledger_value(command),
        "result_summary": _normalize_ledger_value(result_summary),
        "artifact_paths": _sanitize_ledger_artifact_paths(artifact_paths or []),
        "item_ids": [_normalize_ledger_value(i) for i in (item_ids or [])][: _MAX_ITEM_IDS],
        "authoritative": bool(authoritative),
    }


def bound_ledger_entries(entries: List[Any], cap: int = _EVIDENCE_LEDGER_CAP) -> List[Any]:
    """Bound a ledger to the most recent `cap` entries."""
    if not entries:
        return []
    return list(entries)[-cap:]


# ─────────────────────────────────────────────────────────────────────────────
# Item evidence mapping
# ─────────────────────────────────────────────────────────────────────────────


def create_item_evidence_map(
    item_evidence: Dict[str, List[Any]],
    cap_items: int = _MAX_ITEM_EVIDENCE_ITEMS,
    cap_per_item: int = _ITEM_EVIDENCE_PER_ITEM,
) -> Dict[str, List[Dict[str, Any]]]:
    """Create a bounded, sanitized item evidence map.

    Returns a dict suitable for GoalState.item_evidence.
    """
    if not item_evidence:
        return {}

    result = {}
    for item_id, entries in list(item_evidence.items())[:cap_items]:
        safe_item_id = _bounded_str(str(item_id), 100)
        bounded_entries = list(entries)[-cap_per_item:]
        result[safe_item_id] = bounded_entries

    return result


def map_evidence_to_item(
    item_evidence: Dict[str, List[Any]],
    item_id: str,
    entry: Dict[str, Any],
) -> None:
    """Add an evidence entry to a specific item's evidence list."""
    if item_id not in item_evidence:
        item_evidence[item_id] = []
    item_evidence[item_id].append(entry)
    # Bound per-item evidence
    if len(item_evidence[item_id]) > _ITEM_EVIDENCE_PER_ITEM:
        item_evidence[item_id] = item_evidence[item_id][-_ITEM_EVIDENCE_PER_ITEM:]


# ─────────────────────────────────────────────────────────────────────────────
# Evidence quality scoring
# ─────────────────────────────────────────────────────────────────────────────


EVIDENCE_QUALITY_WEIGHTS = {
    "tool_output": 1.0,
    "verifier": 0.95,
    "plugin": 0.6,
    "hook": 0.5,
    "skill": 0.4,
    "subagent": 0.3,
    "mcp": 0.3,
}


def calculate_evidence_quality_score(entry: Dict[str, Any]) -> float:
    """Calculate a quality score (0-100) for an evidence entry.

    Based on:
    - Source reliability (tool_output > plugin > hook)
    - Specificity (has result_summary > missing)
    - Completeness (has command > vague claim)
    """
    source = str(entry.get("source", "")).lower()
    weight = EVIDENCE_QUALITY_WEIGHTS.get(source, 0.3)

    # Completeness bonus
    has_result = bool(entry.get("result_summary"))
    has_command = bool(entry.get("command"))
    has_status = bool(entry.get("status"))

    completeness = 0.0
    if has_result:
        completeness += 0.3
    if has_command:
        completeness += 0.2
    if has_status:
        completeness += 0.1

    # Specificity bonus (non-empty summary)
    has_summary = bool(entry.get("summary") and len(str(entry.get("summary", ""))) > 10)

    base_score = weight * 70
    completeness_bonus = completeness * 20
    specificity_bonus = 10 if has_summary else 0

    return min(100.0, base_score + completeness_bonus + specificity_bonus)


def calculate_aggregate_evidence_quality(entries: List[Dict[str, Any]]) -> float:
    """Calculate aggregate evidence quality for a list of entries."""
    if not entries:
        return 0.0
    total = sum(calculate_evidence_quality_score(e) for e in entries)
    return round(total / len(entries), 1)


# ─────────────────────────────────────────────────────────────────────────────
# Evidence filtering
# ─────────────────────────────────────────────────────────────────────────────


def filter_evidence_by_source(
    entries: List[Dict[str, Any]],
    sources: List[str],
) -> List[Dict[str, Any]]:
    """Filter ledger entries by source."""
    if not sources:
        return entries
    source_set = {s.lower() for s in sources}
    return [e for e in entries if str(e.get("source", "")).lower() in source_set]


def filter_evidence_by_type(
    entries: List[Dict[str, Any]],
    types: List[str],
) -> List[Dict[str, Any]]:
    """Filter ledger entries by evidence type."""
    if not types:
        return entries
    type_set = {t.lower() for t in types}
    return [e for e in entries if str(e.get("evidence_type", "")).lower() in type_set]


def filter_evidence_by_date_range(
    entries: List[Dict[str, Any]],
    start: Optional[float] = None,
    end: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Filter ledger entries by date range."""
    if start is None and end is None:
        return entries
    result = []
    for e in entries:
        ts = float(e.get("created_at", 0))
        if start is not None and ts < start:
            continue
        if end is not None and ts > end:
            continue
        result.append(e)
    return result


def filter_evidence_by_authoritative(
    entries: List[Dict[str, Any]],
    authoritative_only: bool,
) -> List[Dict[str, Any]]:
    """Filter ledger entries by authority status."""
    if authoritative_only is None:
        return entries
    return [e for e in entries if e.get("authoritative") == authoritative_only]


def search_evidence_summaries(
    entries: List[Dict[str, Any]],
    query: str,
) -> List[Dict[str, Any]]:
    """Full-text search in evidence summaries."""
    if not query:
        return entries
    query_lower = query.lower()
    return [
        e for e in entries
        if query_lower in str(e.get("summary", "")).lower()
        or query_lower in str(e.get("result_summary", "")).lower()
        or query_lower in str(e.get("command", "")).lower()
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Evidence fingerprinting
# ─────────────────────────────────────────────────────────────────────────────


def stable_evidence_fingerprint(entry: Dict[str, Any]) -> str:
    """Generate a stable fingerprint for an evidence entry."""
    key = _evidence_ledger_dedupe_key(type("entry", (), entry)())
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def evidence_hash(state: "GoalState") -> Optional[str]:
    """Compute hash of current evidence for loop detection."""
    if not state.evidence_ledger:
        return None
    hashes = []
    for entry in state.evidence_ledger[-5:]:
        h = stable_evidence_fingerprint(entry)
        hashes.append(h)
    combined = "|".join(hashes)
    return hashlib.sha256(combined.encode()).hexdigest()[:32]


def missing_evidence_hash(state: "GoalState") -> Optional[str]:
    """Compute hash of current missing evidence state for loop detection."""
    if not state.missing_evidence:
        return None
    entries = []
    for me in state.missing_evidence:
        entry_str = f"{me.item_id}:{me.rejection_reason}:{me.expected_evidence}"
        entries.append(entry_str)
    combined = "|".join(sorted(entries))
    return hashlib.sha256(combined.encode()).hexdigest()[:32]

# Completion evidence parsing constants (moved from goals.py)
_EVIDENCE_HEADER_RE = re.compile(
    r"\*{0,2}COMPLETION\s+EVIDENCE\*{0,2}",
    re.IGNORECASE,
)
_NO_GAP_PHRASES = frozenset({
    "none",
    "none.",
    "no known gaps",
    "no gaps",
    "no gaps.",
    "no remaining work",
    "nothing remains",
    "all items complete",
    "all complete",
    "nothing left",
    "n/a",
    "na",
    "not applicable",
    "not applicable.",
    "done",
})

_EVIDENCE_LIST_CAP = 20
_EVIDENCE_STRING_CAP = 500

# M7: Caps for verifier candidate summary shown to the judge.
_CANDIDATE_SUMMARY_LIST_CAP = 5          # max items per category in summary
_CANDIDATE_SUMMARY_STRING_CAP = 120      # max chars per candidate string

# Section header aliases (lowercased) → canonical key.
# NOTE: blockers, exclusions, and remaining work map to SEPARATE keys
# to avoid overwriting each other.
_EVIDENCE_SECTION_ALIASES: Dict[str, str] = {
    "checklist items addressed": "checklist_items_addressed",
    "items addressed": "checklist_items_addressed",
    "checklist evidence": "checklist_items_addressed",
    "artifacts/files/urls created or changed": "artifacts",
    "artifacts": "artifacts",
    "files": "artifacts",
    "urls": "artifacts",
    "verification performed": "verification_performed",
    "verification": "verification_performed",
    "counts or reconciliations": "counts_or_reconciliations",
    "counts": "counts_or_reconciliations",
    "reconciliation": "counts_or_reconciliations",
    "counts or reconciliations, if applicable": "counts_or_reconciliations",
    "known gaps, blockers, or exclusions": "known_gaps",
    "known gaps": "known_gaps",
    "blockers": "blockers",
    "exclusions": "exclusions",
    "remaining work": "remaining_work",
}

@dataclass
class CompletionEvidence:
    """Parsed structured COMPLETION EVIDENCE block from agent response."""

    raw_present: bool = False
    checklist_items_addressed: List[str] = field(default_factory=list)
    artifacts: List[str] = field(default_factory=list)
    urls: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    verification_performed: List[str] = field(default_factory=list)
    counts_or_reconciliations: List[str] = field(default_factory=list)
    known_gaps: List[str] = field(default_factory=list)
    blockers: List[str] = field(default_factory=list)
    exclusions: List[str] = field(default_factory=list)
    remaining_work: List[str] = field(default_factory=list)
    parse_warnings: List[str] = field(default_factory=list)
    declares_no_known_gaps: bool = False
    declares_no_blockers: bool = False
    declares_completion: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CompletionEvidence":
        if not data:
            return cls()
        return cls(
            raw_present=bool(data.get("raw_present", False)),
            checklist_items_addressed=data.get("checklist_items_addressed") or [],
            artifacts=data.get("artifacts") or [],
            urls=data.get("urls") or [],
            files=data.get("files") or [],
            verification_performed=data.get("verification_performed") or [],
            counts_or_reconciliations=data.get("counts_or_reconciliations") or [],
            known_gaps=data.get("known_gaps") or [],
            blockers=data.get("blockers") or [],
            exclusions=data.get("exclusions") or [],
            remaining_work=data.get("remaining_work") or [],
            parse_warnings=data.get("parse_warnings") or [],
            declares_no_known_gaps=bool(data.get("declares_no_known_gaps", False)),
            declares_no_blockers=bool(data.get("declares_no_blockers", False)),
            declares_completion=bool(data.get("declares_completion", False)),
        )


def _cap_list(items: List[str], cap: int = _EVIDENCE_LIST_CAP) -> List[str]:
    """Cap a list and truncate each string."""
    result = []
    for s in items[:cap]:
        if isinstance(s, str):
            result.append(s[:_EVIDENCE_STRING_CAP])
    return result


def _is_no_gap_value(text: str) -> bool:
    """Check if a bullet text indicates 'no gaps'."""
    return text.strip().lower().rstrip(". ") in _NO_GAP_PHRASES


def _parse_section_bullets(section_text: str) -> List[str]:
    """Extract bullet items from a section body (multi-line or inline)."""
    bullets = []
    for line in section_text.split("\n"):
        line = line.strip()
        if not line:
            continue
        # Strip bullet markers: -, *, 1., 1)
        cleaned = re.sub(r"^(?:[-*]|\d+[.)])\s*", "", line).strip()
        if cleaned:
            bullets.append(cleaned)
    return bullets


def _extract_evidence_block(text: str) -> Optional[str]:
    """Extract the first COMPLETION EVIDENCE block body.

    Returns the block content (after the header line) or None.
    Adds a parse warning if additional blocks are found.
    """
    match = _EVIDENCE_HEADER_RE.search(text)
    if not match:
        return None

    # Find the end of this block: next heading or end of text.
    block_start = match.end()
    # Look for next heading (markdown # or another COMPLETION EVIDENCE)
    rest = text[block_start:]
    next_heading = re.search(r"\n(?:#{1,4}\s+\S|\*{0,2}COMPLETION\s+EVIDENCE\*{0,2})", rest, re.IGNORECASE)
    if next_heading:
        block = rest[:next_heading.start()]
        # Check if there are additional COMPLETION EVIDENCE blocks
        remaining = rest[next_heading.start():]
        if re.search(r"\*{0,2}COMPLETION\s+EVIDENCE\*{0,2}", remaining, re.IGNORECASE):
            # Will add warning via return
            pass
    else:
        block = rest

    return block


def parse_completion_evidence(text: str) -> CompletionEvidence:
    """Parse a structured COMPLETION EVIDENCE block from agent response text.

    Conservative: extracts claimed evidence as normalized context for the judge.
    Does not treat parsed evidence as proof.

    Behavior:
    - Parses only the first COMPLETION EVIDENCE block.
    - Warns if additional blocks are detected.
    - Supports inline section values (e.g., "Known gaps: none").
    - Missing sections do NOT imply "none."
    - Explicit finality language is required for declares_completion.
    """
    if not text or not text.strip():
        return CompletionEvidence()

    block = _extract_evidence_block(text)
    if block is None:
        return CompletionEvidence()

    ev = CompletionEvidence(raw_present=True)

    # Check for additional blocks (warning).
    first_match = _EVIDENCE_HEADER_RE.search(text)
    if first_match:
        rest_after = text[first_match.end():]
        if _EVIDENCE_HEADER_RE.search(rest_after):
            ev.parse_warnings.append("additional COMPLETION EVIDENCE blocks found; only first is parsed")

    # Split block into sections by header.
    # Each section has: header text, inline value (if any), body (following lines).
    sections: Dict[str, List[str]] = {}  # canonical key → list of bullet values
    section_inline: Dict[str, str] = {}  # canonical key → inline value if present

    # M-LOOP: Strip bold markdown markers (**...**) from the block before
    # parsing.  Agents commonly write "**Checklist items addressed:**" instead
    # of the bullet format.  Stripping ** ensures the regex can match section
    # headers regardless of formatting style.
    normalized_block = re.sub(r"\*\*", "", block)

    header_matches = list(_EVIDENCE_SECTION_RE.finditer(normalized_block))

    if not header_matches:
        # Block exists but no recognized sections — still counts as present.
        ev.parse_warnings.append("no recognized section headers found")
        ev.urls = _cap_list(_URL_RE.findall(block))
        return ev

    for i, hm in enumerate(header_matches):
        header_text = hm.group(1).strip().lower().rstrip(":")
        inline_value = hm.group(2).strip() if hm.group(2) else ""
        start = hm.end()
        end = header_matches[i + 1].start() if i + 1 < len(header_matches) else len(normalized_block)
        body = normalized_block[start:end]

        # Map header to canonical key.
        canonical = None
        for alias, key in _EVIDENCE_SECTION_ALIASES.items():
            if alias in header_text:
                canonical = key
                break
        if not canonical:
            continue

        # Collect bullets from body + inline value.
        bullets = _parse_section_bullets(body)
        if inline_value:
            bullets.insert(0, inline_value)

        # Append (don't overwrite) if multiple sections map to same key.
        if canonical in sections:
            sections[canonical].extend(bullets)
        else:
            sections[canonical] = bullets

    # Populate fields from sections.
    for key in ("checklist_items_addressed", "artifacts", "verification_performed",
                "counts_or_reconciliations", "known_gaps", "blockers", "exclusions",
                "remaining_work"):
        bullets = sections.get(key, [])
        if bullets:
            setattr(ev, key, _cap_list(bullets))

    # Extract URLs from artifacts and known_gaps sections.
    for key in ("artifacts", "known_gaps", "remaining_work"):
        body_bullets = sections.get(key, [])
        for b in body_bullets:
            ev.urls.extend(_URL_RE.findall(b))

    # Extract file-like paths from artifacts section only.
    artifact_bullets = sections.get("artifacts", [])
    for b in artifact_bullets:
        ev.files.extend(_FILE_PATH_RE.findall(b))

    # Deduplicate URLs.
    seen = set()
    deduped = []
    for u in ev.urls:
        if u not in seen:
            seen.add(u)
            deduped.append(u)
    ev.urls = _cap_list(deduped)

    # Deduplicate files.
    seen_f = set()
    deduped_f = []
    for f in ev.files:
        if f not in seen_f:
            seen_f.add(f)
            deduped_f.append(f)
    ev.files = _cap_list(deduped_f)

    # Normalize no-gap values.
    # Only set flags when an EXPLICIT section was present and said "none."
    # Missing sections = unknown, NOT none.
    if "known_gaps" in sections:
        if ev.known_gaps and len(ev.known_gaps) == 1 and _is_no_gap_value(ev.known_gaps[0]):
            ev.declares_no_known_gaps = True
            ev.known_gaps = []
    if "remaining_work" in sections:
        if ev.remaining_work and len(ev.remaining_work) == 1 and _is_no_gap_value(ev.remaining_work[0]):
            ev.declares_no_known_gaps = True  # remaining work: none ≡ no gaps
            ev.remaining_work = []
    if "blockers" in sections:
        if ev.blockers and len(ev.blockers) == 1 and _is_no_gap_value(ev.blockers[0]):
            ev.declares_no_blockers = True
            ev.blockers = []

    # Detect explicit finality claim.
    # Requires BOTH: finality language AND no substantive gaps.
    has_gaps = bool(ev.known_gaps or ev.blockers or ev.exclusions or ev.remaining_work)
    if not has_gaps:
        # Check for finality language in the full block text.
        for pat in _EVIDENCE_FINALITY_PATTERNS:
            if pat.search(block):
                ev.declares_completion = True
                break

    return ev


def _completion_evidence_to_safe_dict(evidence: Optional[CompletionEvidence]) -> Dict[str, Any]:
    """Serialize parsed completion evidence for GoalState without secrets.

    All paths that write ``GoalState.last_completion_evidence`` must use this
    helper.  It preserves useful claim context for the judge/audit trail while
    avoiding raw response text, fetched content, tool output, credentialed URLs,
    secret query parameters, and sensitive local paths.
    """
    if evidence is None or not evidence.raw_present:
        return {}
    data = evidence.to_dict()
    list_fields = (
        "checklist_items_addressed",
        "artifacts",
        "files",
        "verification_performed",
        "counts_or_reconciliations",
        "known_gaps",
        "blockers",
        "exclusions",
        "remaining_work",
        "parse_warnings",
    )
    for field_name in list_fields:
        data[field_name] = _sanitize_evidence_string_list(data.get(field_name) or [])
    data["urls"] = _sanitize_evidence_string_list(data.get("urls") or [], is_url_field=True)
    # Keep scalar flags only; never persist raw response/tool content.
    for key in list(data.keys()):
        if key not in {
            "raw_present",
            "checklist_items_addressed",
            "artifacts",
            "urls",
            "files",
            "verification_performed",
            "counts_or_reconciliations",
            "known_gaps",
            "blockers",
            "exclusions",
            "remaining_work",
            "parse_warnings",
            "declares_no_known_gaps",
            "declares_no_blockers",
            "declares_completion",
        }:
            data.pop(key, None)
    return data



def _looks_like_completion_claim(text: str) -> bool:
    """Detect whether the agent's response appears to claim goal completion.

    Conservative: only matches clear completion phrases.  Returns False for
    negated claims ("not done", "incomplete").

    COMPLETION EVIDENCE blocks are handled separately: they count as a claim
    only when they contain clear final-claim language (e.g. "all checklist
    items are complete", "known gaps: none") and do NOT contain blocker/
    gap/remaining-work language.  The block's own positive/negative patterns
    are more precise than the global negation patterns, so we check the block
    BEFORE applying global negation.

    M6: Uses parse_completion_evidence() for structured analysis when a block
    is detected, falling back to regex patterns for backward compatibility.
    """
    if not text or not text.strip():
        return False
    # Check COMPLETION EVIDENCE blocks first — they have their own precise
    # positive/negative logic that supersedes the global negation patterns.
    if re.search(r"\bCOMPLETION EVIDENCE\b", text):
        # M6.1: Use structured parser; require EXPLICIT finality language.
        evidence = parse_completion_evidence(text)
        if evidence.raw_present:
            # M6.2: Structured parser is authoritative. Do NOT fall back to
            # regex-based _completion_evidence_claim() — the parser's finality
            # detection is the source of truth for structured blocks.
            # Block with real gaps, blockers, exclusions, or remaining work
            # is NEVER a final claim.
            if evidence.known_gaps or evidence.blockers or evidence.exclusions or evidence.remaining_work:
                return False
            # Block with explicit finality claim IS a final claim
            # (only set when finality language present AND no gaps).
            if evidence.declares_completion:
                return True
            # Structured block present but no finality language: not a claim.
            return False
    # Check negation — if negation patterns match, not a claim.
    if any(p.search(text) for p in _COMPLETION_NEGATION_PATTERNS):
        return False
    return any(p.search(text) for p in _COMPLETION_CLAIM_PATTERNS)

def completion_evidence_verifier_candidates(evidence: CompletionEvidence) -> Dict[str, List[str]]:
    """Extract candidate verifier targets from parsed evidence.

    Does NOT call tools. Returns categorized lists for judge prompt context.
    """
    return {
        "urls": _cap_list(evidence.urls),
        "files": _cap_list(evidence.files),
        "counts": _cap_list(evidence.counts_or_reconciliations),
        "artifacts": _cap_list(evidence.artifacts),
    }



