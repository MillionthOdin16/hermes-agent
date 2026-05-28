"""Phase-B dataclasses extracted from goals.py.

These dataclasses represent:
- ChecklistItem: One concrete completion criterion attached to a goal
- EvidenceLedgerEntry: One bounded, sanitized evidence record attached to a goal
- MissingEvidence: Durable Stage-3A evidence plan for one pending checklist item
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from hermes_cli.goal_core.sanitization import (
    SENSITIVE_PATH_PATTERNS as _SENSITIVE_PATH_PATTERNS,
    sanitize_evidence_packet_text as _sanitize_evidence_packet_text,
    truncate as _truncate,
)
from hermes_cli.goal_core.types import (
    ADDED_BY_JUDGE,
    ADDED_BY_USER,
    ITEM_PENDING,
    VALID_ITEM_STATUSES,
    _generate_item_id,
)


# ──────────────────────────────────────────────────────────────────────
# Evidence type constants
# ──────────────────────────────────────────────────────────────────────

EVIDENCE_TYPE_CLAIM = "structured_claim"
EVIDENCE_TYPE_TEST = "test_result"
EVIDENCE_TYPE_FILE = "file_artifact"
EVIDENCE_TYPE_DIFF = "diff_summary"
EVIDENCE_TYPE_CMD = "command_output"
EVIDENCE_TYPE_VERIFY = "verification_summary"
EVIDENCE_TYPE_BLOCKED = "blocked_reason"
EVIDENCE_TYPE_JUDGE = "judge_feedback"
VALID_EVIDENCE_TYPES = frozenset([
    EVIDENCE_TYPE_CLAIM,
    EVIDENCE_TYPE_TEST,
    EVIDENCE_TYPE_FILE,
    EVIDENCE_TYPE_DIFF,
    EVIDENCE_TYPE_CMD,
    EVIDENCE_TYPE_VERIFY,
    EVIDENCE_TYPE_BLOCKED,
    EVIDENCE_TYPE_JUDGE,
])

EVIDENCE_SOURCE_AGENT = "agent_response"
EVIDENCE_SOURCE_TOOL = "tool_output"
EVIDENCE_SOURCE_DUMP = "conversation_dump"
EVIDENCE_SOURCE_JUDGE = "judge"
EVIDENCE_SOURCE_USER = "user"
EVIDENCE_SOURCE_VERIFIER = "verifier"
EVIDENCE_SOURCE_PLUGIN = "plugin"
EVIDENCE_SOURCE_HOOK = "hook"
EVIDENCE_SOURCE_SKILL = "skill"
EVIDENCE_SOURCE_SUBAGENT = "subagent"
EVIDENCE_SOURCE_MCP = "mcp"
VALID_EVIDENCE_SOURCES = frozenset([
    EVIDENCE_SOURCE_AGENT,
    EVIDENCE_SOURCE_TOOL,
    EVIDENCE_SOURCE_DUMP,
    EVIDENCE_SOURCE_JUDGE,
    EVIDENCE_SOURCE_USER,
    EVIDENCE_SOURCE_VERIFIER,
    EVIDENCE_SOURCE_PLUGIN,
    EVIDENCE_SOURCE_HOOK,
    EVIDENCE_SOURCE_SKILL,
    EVIDENCE_SOURCE_SUBAGENT,
    EVIDENCE_SOURCE_MCP,
])
EXTERNAL_EVIDENCE_SOURCES = frozenset([
    EVIDENCE_SOURCE_VERIFIER,
    EVIDENCE_SOURCE_PLUGIN,
    EVIDENCE_SOURCE_HOOK,
    EVIDENCE_SOURCE_SKILL,
    EVIDENCE_SOURCE_SUBAGENT,
    EVIDENCE_SOURCE_MCP,
])

_EVIDENCE_LEDGER_CAP = 50
_EVIDENCE_STRING_CAP = 500
_EVIDENCE_PATH_CAP = 300


# ──────────────────────────────────────────────────────────────────────
# Evidence quality constants
# ──────────────────────────────────────────────────────────────────────

EVIDENCE_QUALITY_AGENT_CLAIM = "agent_claim"
EVIDENCE_QUALITY_USER_CLAIM = "user_claim"
EVIDENCE_QUALITY_TOOL_OUTPUT = "tool_output"
EVIDENCE_QUALITY_VERIFIER_OUTPUT = "verifier_output"
EVIDENCE_QUALITY_ARTIFACT = "artifact"
EVIDENCE_QUALITY_JUDGE_FEEDBACK = "judge_feedback"

VALID_EVIDENCE_QUALITY = frozenset({
    EVIDENCE_QUALITY_AGENT_CLAIM,
    EVIDENCE_QUALITY_USER_CLAIM,
    EVIDENCE_QUALITY_TOOL_OUTPUT,
    EVIDENCE_QUALITY_VERIFIER_OUTPUT,
    EVIDENCE_QUALITY_ARTIFACT,
    EVIDENCE_QUALITY_JUDGE_FEEDBACK,
})


# ──────────────────────────────────────────────────────────────────────
# Helper functions
# ──────────────────────────────────────────────────────────────────────

def _normalize_evidence_quality(raw: Any) -> str:
    quality = str(raw or "").strip()
    if quality in VALID_EVIDENCE_QUALITY:
        return quality
    return EVIDENCE_QUALITY_AGENT_CLAIM


_LEDGER_URL_SECRET_RE = re.compile(
    r"(api_key|apikey|token|secret|password|auth|credential)=[^&\s]*",
    re.IGNORECASE,
)


def _sanitize_ledger_artifact_paths(paths: List[Any]) -> List[str]:
    """Sanitize artifact paths for ledger storage.

    Handles:
    - Credentialed URLs (user:pass@) → [redacted credentialed URL]
    - URL secret query params (api_key, token, etc.) → redacted
    - Sensitive file paths (.env, .ssh, credentials, etc.) → [redacted]
    - Safe relative paths (docs/report.md) → kept as-is
    """
    safe: List[str] = []
    for p in (paths or []):
        s = str(p).strip()
        if not s:
            continue
        # Credentialed URL
        if re.match(r"https?://[^/]*:[^/]*@", s):
            safe.append("[redacted credentialed URL]")
            continue
        # URL with secret query params
        if "://" in s and _LEDGER_URL_SECRET_RE.search(s):
            redacted = _redact_credentialed_url(s)
            safe.append(redacted if redacted else "[redacted credentialed URL]")
            continue
        # Sensitive file path
        if any(pat.search(s) for pat in _SENSITIVE_PATH_PATTERNS):
            safe.append("[redacted sensitive path]")
            continue
        # Bounded safe path
        safe.append(s[:_EVIDENCE_PATH_CAP])
    return safe


def _redact_credentialed_url(url: str) -> Optional[str]:
    """Redact credentialed URLs for safe logging."""
    if not url:
        return None
    # Pattern: http(s)://user:pass@host -> http(s)://[redacted]@host
    match = re.match(r"(https?)://([^:]*):[^@]*@(.*)$", url)
    if match:
        scheme, user, rest = match.groups()
        return f"{scheme}://[redacted]@{rest}"
    # Also handle just user:pass@ without protocol
    match = re.match(r"([^:]*):[^@]*@(.*)$", url)
    if match:
        user, rest = match.groups()
        return f"[redacted]@{rest}"
    return None


# ──────────────────────────────────────────────────────────────────────
# Phase-B Dataclasses
# ──────────────────────────────────────────────────────────────────────

@dataclass
class ChecklistItem:
    """One concrete completion criterion attached to a goal."""

    text: str
    item_id: str = field(default_factory=_generate_item_id)  # stable unique ID
    status: str = ITEM_PENDING            # pending | completed | impossible
    added_by: str = ADDED_BY_JUDGE        # judge | user
    added_at: float = 0.0
    completed_at: Optional[float] = None
    evidence: Optional[str] = None        # judge's rationale on flip
    resolved_by: Optional[str] = None     # "judge" | "user" | None (pending)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChecklistItem":
        text = str(data.get("text", "")).strip()
        if not text:
            text = "(empty item)"
        # Stable ID: use existing or generate a deterministic legacy fallback.
        item_id = str(data.get("item_id", "")).strip()
        if not item_id:
            item_id = _generate_item_id()
        status = str(data.get("status", ITEM_PENDING)).strip().lower()
        if status not in VALID_ITEM_STATUSES:
            status = ITEM_PENDING
        added_by = str(data.get("added_by", ADDED_BY_JUDGE)).strip().lower()
        if added_by not in (ADDED_BY_JUDGE, ADDED_BY_USER):
            added_by = ADDED_BY_JUDGE
        resolved_by = data.get("resolved_by")
        if resolved_by is not None:
            resolved_by = str(resolved_by).strip().lower() or None
        return cls(
            text=text,
            item_id=item_id,
            status=status,
            added_by=added_by,
            added_at=float(data.get("added_at", 0.0) or 0.0),
            completed_at=(
                float(data["completed_at"])
                if data.get("completed_at") is not None
                else None
            ),
            evidence=data.get("evidence"),
            resolved_by=resolved_by,
        )


@dataclass
class EvidenceLedgerEntry:
    """One bounded, sanitized evidence record attached to a goal."""

    evidence_id: str = field(default_factory=_generate_item_id)
    turn_index: Optional[int] = None
    item_ids: List[str] = field(default_factory=list)
    evidence_type: str = EVIDENCE_TYPE_CLAIM
    source: str = EVIDENCE_SOURCE_AGENT
    summary: str = ""
    artifact_paths: List[str] = field(default_factory=list)
    command: Optional[str] = None
    result_summary: Optional[str] = None
    status: Optional[str] = None
    created_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvidenceLedgerEntry":
        etype = str(data.get("evidence_type", EVIDENCE_TYPE_CLAIM)).strip()
        if etype not in VALID_EVIDENCE_TYPES:
            etype = EVIDENCE_TYPE_CLAIM
        source = str(data.get("source", EVIDENCE_SOURCE_AGENT)).strip()
        if source not in VALID_EVIDENCE_SOURCES:
            source = EVIDENCE_SOURCE_AGENT
        # Sanitize all text fields to prevent raw secrets from surviving
        # GoalState.from_json → to_json round-trips.
        safe_summary = _sanitize_evidence_packet_text(
            _truncate(str(data.get("summary", "")), _EVIDENCE_STRING_CAP)
        )
        safe_command = None
        if data.get("command"):
            safe_command = _sanitize_evidence_packet_text(
                _truncate(str(data["command"]), 200)
            )
        safe_result = None
        if data.get("result_summary"):
            safe_result = _sanitize_evidence_packet_text(
                _truncate(str(data["result_summary"]), _EVIDENCE_STRING_CAP)
            )
        safe_status = None
        if data.get("status"):
            safe_status = _sanitize_evidence_packet_text(
                str(data["status"]).strip()[:50]
            )
        return cls(
            evidence_id=str(data.get("evidence_id", "")).strip() or _generate_item_id(),
            turn_index=data.get("turn_index"),
            item_ids=[str(x) for x in (data.get("item_ids") or [])][:20],
            evidence_type=etype,
            source=source,
            summary=safe_summary,
            artifact_paths=_sanitize_ledger_artifact_paths(data.get("artifact_paths") or [])[:20],
            command=safe_command,
            result_summary=safe_result,
            status=safe_status,
            created_at=float(data.get("created_at", 0.0) or 0.0),
        )


@dataclass
class MissingEvidence:
    """Durable Stage-3A evidence plan for one pending checklist item."""

    item_id: str
    item_index: int
    checklist_text: str
    rejection_reason: str
    expected_evidence: str = ""
    last_observed_evidence: str = ""
    evidence_quality: str = "agent_claim"
    next_action: str = ""
    rejected_attempts: List[str] = field(default_factory=list)
    attempts: int = 1
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MissingEvidence":
        return cls(
            item_id=str(data.get("item_id", "")).strip(),
            item_index=max(0, int(data.get("item_index", 0) or 0)),
            checklist_text=_sanitize_evidence_packet_text(
                str(data.get("checklist_text", ""))[:_EVIDENCE_STRING_CAP]
            ),
            rejection_reason=_sanitize_evidence_packet_text(
                str(data.get("rejection_reason", ""))[:_EVIDENCE_STRING_CAP]
            ),
            expected_evidence=_sanitize_evidence_packet_text(
                str(data.get("expected_evidence", ""))[:_EVIDENCE_STRING_CAP]
            ),
            last_observed_evidence=_sanitize_evidence_packet_text(
                str(data.get("last_observed_evidence", ""))[:_EVIDENCE_STRING_CAP]
            ),
            evidence_quality=_normalize_evidence_quality(data.get("evidence_quality")),
            next_action=_sanitize_evidence_packet_text(
                str(data.get("next_action", ""))[:_EVIDENCE_STRING_CAP]
            ),
            rejected_attempts=[
                _sanitize_evidence_packet_text(str(x)[:_EVIDENCE_STRING_CAP])
                for x in (data.get("rejected_attempts") or [])
                if str(x).strip()
            ][-5:],
            attempts=max(1, int(data.get("attempts", 1) or 1)),
            updated_at=float(data.get("updated_at", 0.0) or 0.0),
        )


__all__ = [
    "ChecklistItem",
    "EvidenceLedgerEntry",
    "MissingEvidence",
    # Constants
    "ADDED_BY_JUDGE",
    "ADDED_BY_USER",
    "ITEM_PENDING",
    "VALID_ITEM_STATUSES",
    "VALID_EVIDENCE_TYPES",
    "VALID_EVIDENCE_SOURCES",
    "VALID_EVIDENCE_QUALITY",
    "EVIDENCE_TYPE_CLAIM",
    "EVIDENCE_TYPE_TEST",
    "EVIDENCE_TYPE_FILE",
    "EVIDENCE_TYPE_DIFF",
    "EVIDENCE_TYPE_CMD",
    "EVIDENCE_TYPE_VERIFY",
    "EVIDENCE_TYPE_BLOCKED",
    "EVIDENCE_TYPE_JUDGE",
    "EVIDENCE_SOURCE_AGENT",
    "EVIDENCE_SOURCE_TOOL",
    "EVIDENCE_SOURCE_DUMP",
    "EVIDENCE_SOURCE_JUDGE",
    "EVIDENCE_SOURCE_USER",
    "EVIDENCE_SOURCE_VERIFIER",
    "EVIDENCE_SOURCE_PLUGIN",
    "EVIDENCE_SOURCE_HOOK",
    "EVIDENCE_SOURCE_SKILL",
    "EVIDENCE_SOURCE_SUBAGENT",
    "EVIDENCE_SOURCE_MCP",
    "EVIDENCE_QUALITY_AGENT_CLAIM",
    "EVIDENCE_QUALITY_USER_CLAIM",
    "EVIDENCE_QUALITY_TOOL_OUTPUT",
    "EVIDENCE_QUALITY_VERIFIER_OUTPUT",
    "EVIDENCE_QUALITY_ARTIFACT",
    "EVIDENCE_QUALITY_JUDGE_FEEDBACK",
    # Helper functions
    "_normalize_evidence_quality",
]