"""Small goal-system core modules behind the hermes_cli.goals facade.

goal_core modules:
- types: ChecklistItem, GoalState, EvidenceLedgerEntry, MissingEvidence, etc.
- decomposition: ScopeControl, facet classification, decomposition helpers
- refs: Goal reference resolution, decompose prompts (extracted from goals.py)
- routing: Evaluation routing, work-phase inference
- sanitization: Goal event and evidence packet sanitization
- service_serialization: Dashboard-safe serializers
- state: GoalState methods, checklist manipulation, verdict helpers (NEW)
- evidence: Evidence ledger operations, item evidence mapping, authority (NEW)
- evaluation: Judge evaluation logic, loop detection, verdict determination (NEW)
- commands: Slash command handlers, CLI bridge code (NEW)
"""
from __future__ import annotations

# Re-export types
from hermes_cli.goal_core.types import (
    ADDED_BY_JUDGE,
    ADDED_BY_USER,
    ITEM_COMPLETED,
    ITEM_IMPOSSIBLE,
    ITEM_MARKERS,
    ITEM_PENDING,
    TERMINAL_ITEM_STATUSES,
    GoalStatus,
    GoalReference,
    GoalReferenceContext,
)

# Re-export service serialization helpers
from hermes_cli.goal_core.service_serialization import (
    bounded_str,
    evidence_entry_to_public_dict,
    is_authoritative_evidence_source,
)

# Re-export reference resolution (including internal helpers)
from hermes_cli.goal_core.refs import (
    DECOMPOSE_BASE_SYSTEM_PROMPT,
    DECOMPOSE_INVARIANT_BLOCKS,
    _DECOMPOSE_CONTEXT_MAX_REFS,
    _DECOMPOSE_CONTEXT_MAX_FILE_BYTES,
    _DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF,
    _DECOMPOSE_CONTEXT_MAX_TOTAL_CHARS,
    _DECOMPOSE_CONTEXT_HTTP_TIMEOUT,
    _GOAL_URL_RE,
    _GOAL_BRACKET_RE,
    _GOAL_PATH_RE,
    _SENSITIVE_GOAL_REF_PARTS,
    _sanitize_goal_reference_context_audit,
    _clean_goal_reference_token,
    _looks_like_path_reference,
    _extract_goal_reference_candidates,
    _goal_ref_is_sensitive_path,
    _resolve_goal_file_reference,
    _html_to_goal_context_text,
    _resolve_goal_url_reference,
    _resolve_goal_named_reference,
    build_decompose_system_prompt,
    build_goal_reference_context,
)

# Re-export decomposition helpers
from hermes_cli.goal_core.decomposition import (
    DecompositionScopeControl,
    classify_goal_facets,
    facet_matches,
    decomposition_scope_control,
    decomposition_scope_block,
)

# Re-export Phase-B dataclasses with helpers
from hermes_cli.goal_core.dataclasses import (
    ChecklistItem,
    EvidenceLedgerEntry,
    MissingEvidence,
    EVIDENCE_TYPE_CLAIM,
    EVIDENCE_TYPE_TEST,
    EVIDENCE_TYPE_FILE,
    EVIDENCE_TYPE_DIFF,
    EVIDENCE_TYPE_CMD,
    EVIDENCE_TYPE_VERIFY,
    EVIDENCE_TYPE_BLOCKED,
    EVIDENCE_TYPE_JUDGE,
    VALID_EVIDENCE_TYPES,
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
    VALID_EVIDENCE_SOURCES,
    EXTERNAL_EVIDENCE_SOURCES,
    EVIDENCE_QUALITY_AGENT_CLAIM,
    EVIDENCE_QUALITY_USER_CLAIM,
    EVIDENCE_QUALITY_TOOL_OUTPUT,
    EVIDENCE_QUALITY_VERIFIER_OUTPUT,
    EVIDENCE_QUALITY_ARTIFACT,
    EVIDENCE_QUALITY_JUDGE_FEEDBACK,
    VALID_EVIDENCE_QUALITY,
    _normalize_evidence_quality,
    _sanitize_ledger_artifact_paths,
    _redact_credentialed_url,
)

# Note: determine_evaluation_route is in goal_core/evaluation.py
# Note: DEFAULT_MAX_TURNS is defined in hermes_cli.goals, not here

__all__ = [
    # Types
    "GoalStatus",
    "GoalReference",
    "GoalReferenceContext",
    "ADDED_BY_JUDGE",
    "ADDED_BY_USER",
    "ITEM_COMPLETED",
    "ITEM_IMPOSSIBLE",
    "ITEM_MARKERS",
    "ITEM_PENDING",
    "TERMINAL_ITEM_STATUSES",
    # Serialization
    "bounded_str",
    "evidence_entry_to_public_dict",
    "is_authoritative_evidence_source",
    # Reference resolution
    "DECOMPOSE_BASE_SYSTEM_PROMPT",
    "DECOMPOSE_INVARIANT_BLOCKS",
    "build_decompose_system_prompt",
    "build_goal_reference_context",
    # Phase-B dataclasses
    "ChecklistItem",
    "EvidenceLedgerEntry",
    "MissingEvidence",
    # Evidence type constants
    "EVIDENCE_TYPE_CLAIM",
    "EVIDENCE_TYPE_TEST",
    "EVIDENCE_TYPE_FILE",
    "EVIDENCE_TYPE_DIFF",
    "EVIDENCE_TYPE_CMD",
    "EVIDENCE_TYPE_VERIFY",
    "EVIDENCE_TYPE_BLOCKED",
    "EVIDENCE_TYPE_JUDGE",
    "VALID_EVIDENCE_TYPES",
    # Evidence source constants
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
    "VALID_EVIDENCE_SOURCES",
    "EXTERNAL_EVIDENCE_SOURCES",
    # Evidence quality constants
    "EVIDENCE_QUALITY_AGENT_CLAIM",
    "EVIDENCE_QUALITY_USER_CLAIM",
    "EVIDENCE_QUALITY_TOOL_OUTPUT",
    "EVIDENCE_QUALITY_VERIFIER_OUTPUT",
    "EVIDENCE_QUALITY_ARTIFACT",
    "EVIDENCE_QUALITY_JUDGE_FEEDBACK",
    "VALID_EVIDENCE_QUALITY",
]