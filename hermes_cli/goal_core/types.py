"""Shared goal-system constants and decision types.

These symbols stay re-exported from ``hermes_cli.goals`` for compatibility,
but live here so the trusted goal kernel can keep shrinking over time.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional


ITEM_PENDING = "pending"
ITEM_COMPLETED = "completed"
ITEM_IMPOSSIBLE = "impossible"
TERMINAL_ITEM_STATUSES = frozenset({ITEM_COMPLETED, ITEM_IMPOSSIBLE})
VALID_ITEM_STATUSES = frozenset({ITEM_PENDING, ITEM_COMPLETED, ITEM_IMPOSSIBLE})

ITEM_STATUS_ALIASES = {
    "complete": ITEM_COMPLETED,
    "done": ITEM_COMPLETED,
    "not_applicable": ITEM_IMPOSSIBLE,
    "not applicable": ITEM_IMPOSSIBLE,
    "n/a": ITEM_IMPOSSIBLE,
    "na": ITEM_IMPOSSIBLE,
    "invalid": ITEM_IMPOSSIBLE,
}

ITEM_MARKERS = {
    ITEM_COMPLETED: "[x]",
    ITEM_IMPOSSIBLE: "[!]",
    ITEM_PENDING: "[ ]",
}

ADDED_BY_JUDGE = "judge"
ADDED_BY_USER = "user"


def generate_item_id() -> str:
    """Generate a stable unique ID for a checklist item."""
    return f"item_{uuid.uuid4().hex[:12]}"


def legacy_item_id(text: str, index: int) -> str:
    """Generate a deterministic ID for a legacy checklist item missing item_id."""
    digest = hashlib.sha256(f"{text}:{index}".encode("utf-8")).hexdigest()[:12]
    return f"legacy_{digest}"


def normalize_item_status(status: Any) -> str:
    """Normalize judge/user status spelling to the persisted vocabulary."""
    cleaned = str(status or "").strip().lower()
    return ITEM_STATUS_ALIASES.get(cleaned, cleaned)


class GoalStatus(str, Enum):
    """Serializable lifecycle states for a standing /goal."""

    ACTIVE = "active"
    PAUSED = "paused"
    DONE = "done"
    CLEARED = "cleared"


class GoalVerdict(str, Enum):
    """Decision outcomes emitted by GoalManager.evaluate_after_turn()."""

    INACTIVE = "inactive"
    DECOMPOSE = "decompose"
    CONTINUE = "continue"
    DONE = "done"
    SKIPPED = "skipped"


def coerce_goal_status(status: Optional[str]) -> Optional[GoalStatus]:
    """Convert persisted status strings to GoalStatus without raising."""
    if not status:
        return None
    try:
        return GoalStatus(status)
    except ValueError:
        return None


def coerce_goal_verdict(verdict: Optional[str]) -> GoalVerdict:
    """Convert judge verdict strings to GoalVerdict, defaulting fail-open to continue."""
    if not verdict:
        return GoalVerdict.CONTINUE
    try:
        return GoalVerdict(verdict)
    except ValueError:
        return GoalVerdict.CONTINUE


@dataclass
class GoalDecision:
    """Typed decision contract returned by ``evaluate_after_turn``."""

    status: Optional[GoalStatus]
    should_continue: bool
    continuation_prompt: Optional[str]
    verdict: GoalVerdict
    reason: str
    message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status.value if self.status is not None else None,
            "should_continue": self.should_continue,
            "continuation_prompt": self.continuation_prompt,
            "verdict": self.verdict.value,
            "reason": self.reason,
            "message": self.message,
        }

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]

    def __contains__(self, key: object) -> bool:
        return key in self.to_dict()

    def __iter__(self):
        return iter(self.to_dict())

    def __len__(self) -> int:
        return len(self.to_dict())

    def keys(self):
        return self.to_dict().keys()

    def items(self):
        return self.to_dict().items()

    def values(self):
        return self.to_dict().values()


# Back-compat private aliases for hermes_cli.goals re-export tests and legacy callers.
_generate_item_id = generate_item_id
_legacy_item_id = legacy_item_id
_normalize_item_status = normalize_item_status
_coerce_goal_status = coerce_goal_status
_coerce_goal_verdict = coerce_goal_verdict
