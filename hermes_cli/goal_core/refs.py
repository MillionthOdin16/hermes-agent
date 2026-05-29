"""Goal reference resolution — bounded context extraction for Phase-A decomposition.

Extracts file, URL, and named-task references from /goal strings and resolves
them into structured context for checklist generation.

Exports:
- build_goal_reference_context(): Main entry point to resolve all references in a goal
- build_decompose_system_prompt(): Build facet-aware system prompt
- DECOMPOSE_* constants: Size limits and regexes
- GoalReference, GoalReferenceContext types (re-exported from types)
"""
from __future__ import annotations

import hashlib
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Re-export types from goal_core.types
from hermes_cli.goal_core.types import GoalReference, GoalReferenceContext

# Import sanitization helpers (already in goal_core)
from hermes_cli.goal_core.sanitization import (
    sanitize_evidence_packet_text as _sanitize_evidence_packet_text,
    truncate as _truncate,
)

# Import decomposition helpers
from hermes_cli.goal_core.decomposition import (
    DecompositionScopeControl,
    classify_goal_facets,
    decomposition_scope_control,
)


# ──────────────────────────────────────────────────────────────────────
# Constants: bounded reference resolution limits
# ──────────────────────────────────────────────────────────────────────

_DECOMPOSE_CONTEXT_MAX_REFS = 6
_DECOMPOSE_CONTEXT_MAX_FILE_BYTES = 512_000
_DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF = 16_000
_DECOMPOSE_CONTEXT_MAX_TOTAL_CHARS = 48_000
_DECOMPOSE_CONTEXT_HTTP_TIMEOUT = 6.0

# Regexes for extracting references from goal text
_GOAL_URL_RE = re.compile(r"https?://[\w\-._~:/?#\[\]@!$&'()*+,;=%]+", re.IGNORECASE)
_GOAL_BRACKET_RE = re.compile(r"\[([^\]\n]{1,300})\]")
_GOAL_PATH_RE = re.compile(
    r"(?<![\w:])("
    r"(?:~?/|\.{1,2}/)[^\s\])\)""'<>`]+"
    r"|(?:[\w.@-]+/)+[\w.@ -]+\.[A-Za-z0-9]{1,12}"
    r"|[\w.@-]+\.(?:md|markdown|txt|rst|json|jsonl|ya?ml|toml|ini|cfg|conf|"
    r"py|js|jsx|ts|tsx|go|rs|java|kt|swift|c|cc|cpp|h|hpp|cs|rb|php|sh|"
    r"sql|csv|tsv|html?|css|xml|pdf|docx|xlsx|pptx)"
    r")"
)

# Sensitive path parts to block
_SENSITIVE_GOAL_REF_PARTS = (
    ".env",
    ".ssh",
    ".gnupg",
    "id_rsa",
    "id_dsa",
    "id_ed25519",
    "credentials",
    "credential",
    "secrets",
    "secret",
    "token",
    "apikey",
    "api_key",
    "password",
)


# ──────────────────────────────────────────────────────────────────────
# Audit sanitization (keeps persisted reference context compact)
# ──────────────────────────────────────────────────────────────────────

def _sanitize_goal_reference_context_audit(raw: Any) -> Dict[str, Any]:
    """Keep persisted reference audit compact and free of fetched/file content.

    Goal rows can outlive code versions and may be edited by tests or tools.
    Treat loaded audit payloads as untrusted: retain only summary metadata that
    explains what Phase A resolved, never full content excerpts.
    """
    if not isinstance(raw, dict):
        return {}
    safe_refs: List[Dict[str, Any]] = []
    for ref in list(raw.get("references") or [])[:_DECOMPOSE_CONTEXT_MAX_REFS]:
        if not isinstance(ref, dict):
            continue
        safe_ref: Dict[str, Any] = {
            "kind": _sanitize_evidence_packet_text(_truncate(str(ref.get("kind") or ""), 80)),
            "reference": _sanitize_evidence_packet_text(_truncate(str(ref.get("reference") or ""), 300)),
            "status": _sanitize_evidence_packet_text(_truncate(str(ref.get("status") or ""), 80)),
        }
        if ref.get("summary"):
            safe_ref["summary"] = _sanitize_evidence_packet_text(_truncate(str(ref.get("summary")), 300))
        if ref.get("error"):
            safe_ref["error"] = _sanitize_evidence_packet_text(_truncate(str(ref.get("error")), 300))
        metadata = ref.get("metadata")
        if isinstance(metadata, dict):
            safe_ref["metadata"] = {
                str(k)[:80]: _sanitize_evidence_packet_text(_truncate(str(v), 160))
                for k, v in list(metadata.items())[:12]
            }
        safe_refs.append(safe_ref)

    try:
        resolved_count = int(raw.get("resolved_count", 0) or 0)
    except (TypeError, ValueError):
        resolved_count = sum(1 for ref in safe_refs if ref.get("status") == "resolved")
    resolved_count = max(0, min(resolved_count, len(safe_refs)))
    return {
        "reference_count": len(safe_refs),
        "resolved_count": resolved_count,
        "references": safe_refs,
    }


# ──────────────────────────────────────────────────────────────────────
# Token cleaning and reference detection
# ──────────────────────────────────────────────────────────────────────

def _clean_goal_reference_token(token: str) -> str:
    return (token or "").strip().strip(")]}\\\"'`").rstrip(".,;:")


def _looks_like_path_reference(token: str) -> bool:
    text = _clean_goal_reference_token(token)
    if not text or re.search(r"\s{2,}", text):
        return False
    if "://" in text:
        return False
    if text.startswith(("/", "~/", "./", "../")):
        return True
    if "/" in text and not text.endswith("/"):
        return True
    if re.search(r"\.[A-Za-z0-9]{1,12}$", text):
        return True
    try:
        return Path(text).expanduser().exists()
    except Exception:
        return False


# ──────────────────────────────────────────────────────────────────────
# Candidate extraction
# ──────────────────────────────────────────────────────────────────────

def _extract_goal_reference_candidates(goal: str) -> Tuple[List[str], List[str], List[str]]:
    """Extract explicit URL, file/path, and named-task references from a /goal string."""
    text = goal or ""
    urls: List[str] = []
    for match in _GOAL_URL_RE.findall(text):
        cleaned = _clean_goal_reference_token(match)
        if cleaned and cleaned not in urls:
            urls.append(cleaned)

    paths: List[str] = []
    named_refs: List[str] = []
    for bracketed in _GOAL_BRACKET_RE.findall(text):
        cleaned = _clean_goal_reference_token(bracketed)
        if not cleaned or cleaned in urls:
            continue
        if _looks_like_path_reference(cleaned) and cleaned not in paths:
            paths.append(cleaned)
        elif cleaned not in named_refs:
            named_refs.append(cleaned)
    for match in _GOAL_PATH_RE.findall(text):
        cleaned = _clean_goal_reference_token(match)
        if cleaned and cleaned not in paths:
            paths.append(cleaned)

    return (
        urls[:_DECOMPOSE_CONTEXT_MAX_REFS],
        paths[:_DECOMPOSE_CONTEXT_MAX_REFS],
        named_refs[:_DECOMPOSE_CONTEXT_MAX_REFS],
    )


def _goal_ref_is_sensitive_path(path: Path, original: str) -> bool:
    lowered = f"{original} {path}".lower()
    return any(part in lowered for part in _SENSITIVE_GOAL_REF_PARTS)


# ──────────────────────────────────────────────────────────────────────
# URL validation utilities (SSRF protection)
# ──────────────────────────────────────────────────────────────────────

def _is_private_ip(ip_str: str) -> bool:
    """Check if an IP address string is private/loopback/link-local/multicast/reserved."""
    import ipaddress

    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True  # can't parse = reject
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _is_private_host(hostname: str) -> bool:
    """Check if a hostname resolves to a private/loopback address."""
    import socket

    try:
        infos = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror:
        return True  # can't resolve = reject
    for _, _, _, _, addr_tuple in infos:
        ip = addr_tuple[0]
        # Strip IPv6 zone ID if present
        ip = ip.split("%")[0]
        if _is_private_ip(ip):
            return True
    return False


def _validate_http_url(url: str) -> Optional[str]:
    """Validate URL for HTTP tools. Returns error string or None if OK.

    Checks scheme, hostname, credentials, and resolves DNS to reject
    private/loopback targets.
    """
    from urllib.parse import urlparse

    if not url or not url.strip():
        return "url is required"
    try:
        parsed = urlparse(url)
    except Exception:
        return "invalid URL"
    if parsed.scheme not in ("http", "https"):
        return f"only http/https URLs allowed, got: {parsed.scheme}"
    hostname = parsed.hostname or ""
    if not hostname:
        return "URL has no hostname"
    # Reject credentials in URL to avoid secret handling
    if parsed.username or parsed.password:
        return "URLs with credentials (user:pass@) are not allowed"
    # Quick literal checks before DNS
    hostname_lower = hostname.lower().strip("[]")
    if hostname_lower in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return "localhost access is blocked"
    # DNS resolution check
    if _is_private_host(hostname):
        return "private/loopback network access is blocked"
    return None


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that validates each redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        err = _validate_http_url(newurl)
        if err:
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                msg,
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_safe_opener():
    """Build an opener with SSRF protection."""
    import urllib.error
    import urllib.request

    handler = _SafeRedirectHandler()
    return urllib.request.OpenerDirector()


# ──────────────────────────────────────────────────────────────────────
# Reference resolution functions
# ──────────────────────────────────────────────────────────────────────

def _resolve_goal_file_reference(
    raw_path: str, *, cwd: Optional[Path] = None
) -> GoalReference:
    base = cwd or Path.cwd()
    original = _clean_goal_reference_token(raw_path)
    try:
        candidate = Path(original).expanduser()
        if not candidate.is_absolute():
            candidate = base / candidate
        resolved = candidate.resolve(strict=False)
    except Exception as exc:
        return GoalReference("file", original, "unavailable", error=f"invalid path: {type(exc).__name__}")

    if _goal_ref_is_sensitive_path(resolved, original):
        return GoalReference("file", original, "blocked", error="sensitive path is not read during goal decomposition")
    if not resolved.exists():
        return GoalReference("file", original, "unavailable", error="file not found")
    if not resolved.is_file():
        return GoalReference(
            "file",
            original,
            "unavailable",
            error="reference is not a file",
            metadata={"path": str(resolved), "type": "directory" if resolved.is_dir() else "other"},
        )
    try:
        size = resolved.stat().st_size
    except Exception:
        size = None
    if size is not None and size > _DECOMPOSE_CONTEXT_MAX_FILE_BYTES:
        return GoalReference(
            "file",
            original,
            "unavailable",
            error=f"file too large ({size} bytes)",
            metadata={"path": str(resolved), "bytes": size},
        )
    try:
        raw = resolved.read_bytes()
    except Exception as exc:
        return GoalReference(
            "file",
            original,
            "unavailable",
            error=f"read failed: {type(exc).__name__}",
            metadata={"path": str(resolved)},
        )
    if b"\x00" in raw[:4096]:
        return GoalReference(
            "file",
            original,
            "unavailable",
            error="binary file skipped",
            metadata={"path": str(resolved), "bytes": len(raw)},
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    digest = hashlib.sha256(raw).hexdigest()[:16]
    line_count = text.count("\n") + (1 if text else 0)
    truncated = len(text) > _DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF
    content = _truncate(text, _DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF)
    return GoalReference(
        "file",
        original,
        "resolved",
        summary=f"Read {line_count} line(s), {len(raw)} byte(s) from {resolved.name}",
        content=content,
        metadata={
            "path": str(resolved),
            "bytes": len(raw),
            "lines": line_count,
            "sha256_16": digest,
            "truncated": truncated,
        },
    )


def _html_to_goal_context_text(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    try:
        import html

        text = html.unescape(text)
    except Exception:
        pass
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _resolve_goal_url_reference(url: str) -> GoalReference:
    import urllib.error
    import urllib.request

    original = _clean_goal_reference_token(url)
    try:
        err = _validate_http_url(original)
    except Exception as exc:
        return GoalReference("url", original, "unavailable", error=f"url validation failed: {type(exc).__name__}")
    if err:
        return GoalReference("url", original, "blocked", error=err)
    try:
        req = urllib.request.Request(
            original,
            headers={"User-Agent": "HermesGoalReferenceResolver/1.0"},
        )
        opener = _build_safe_opener()
        with opener.open(req, timeout=_DECOMPOSE_CONTEXT_HTTP_TIMEOUT) as resp:
            status = getattr(resp, "status", None)
            final_url = resp.geturl()
            content_type = resp.headers.get("Content-Type", "")
            raw = resp.read(_DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF * 4)
    except Exception as exc:
        return GoalReference("url", original, "unavailable", error=f"fetch failed: {type(exc).__name__}: {exc}")

    if not any(kind in content_type.lower() for kind in ("text/", "json", "xml", "html", "markdown")):
        return GoalReference(
            "url",
            original,
            "unavailable",
            error=f"non-text content type: {content_type or 'unknown'}",
            metadata={"status": status, "final_url": final_url, "content_type": content_type},
        )
    text = raw.decode("utf-8", errors="replace")
    if "html" in content_type.lower():
        text = _html_to_goal_context_text(text)
    return GoalReference(
        "url",
        original,
        "resolved",
        summary=f"Fetched URL with status {status or 'unknown'} and content type {content_type or 'unknown'}",
        content=_truncate(text, _DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF),
        metadata={
            "status": status,
            "final_url": final_url,
            "content_type": content_type,
            "bytes_read": len(raw),
            "truncated": len(raw) >= _DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF * 4,
        },
    )


def _resolve_goal_named_reference(name: str) -> GoalReference:
    original = _clean_goal_reference_token(name)
    return GoalReference(
        "named_task",
        original,
        "discovery_required",
        summary=(
            "The goal references a named task/spec rather than a directly readable "
            "file or URL. Checklist criteria should require identifying the "
            "authoritative source of truth for this named reference before "
            "implementation or completion claims."
        ),
        metadata={"resolution": "not a direct file or URL reference"},
    )


# ──────────────────────────────────────────────────────────────────────
# Main entry point
# ──────────────────────────────────────────────────────────────────────

def build_goal_reference_context(
    goal: str, *, cwd: Optional[Path] = None
) -> GoalReferenceContext:
    """Resolve explicit file and URL references for Phase-A decomposition.

    This is intentionally bounded and best-effort. A failed reference becomes
    context for the checklist (for example, "spec file could not be read")
    rather than failing /goal creation or Phase-A decomposition.
    """
    urls, paths, named_refs = _extract_goal_reference_candidates(goal)
    refs: List[GoalReference] = []
    seen: set = set()
    for raw in paths:
        key = ("file", raw)
        if key in seen:
            continue
        seen.add(key)
        refs.append(_resolve_goal_file_reference(raw, cwd=cwd))
        if len(refs) >= _DECOMPOSE_CONTEXT_MAX_REFS:
            return GoalReferenceContext(refs)
    for raw in urls:
        if len(refs) >= _DECOMPOSE_CONTEXT_MAX_REFS:
            break
        key = ("url", raw)
        if key in seen:
            continue
        seen.add(key)
        refs.append(_resolve_goal_url_reference(raw))
    for raw in named_refs:
        if len(refs) >= _DECOMPOSE_CONTEXT_MAX_REFS:
            break
        key = ("named_task", raw)
        if key in seen:
            continue
        seen.add(key)
        refs.append(_resolve_goal_named_reference(raw))
    return GoalReferenceContext(refs)


# ────────────────��─��───────────────────────────────────────────────────
# Phase-A: decompose prompts (constants)
# ──────────────────────────────────────────────────────────────────────

DECOMPOSE_BASE_SYSTEM_PROMPT = (
    "You are a strict judge for an autonomous agent. Your first job, before "
    "judging anything, is to break the user's stated goal into an EXTREMELY "
    "DETAILED checklist of concrete, verifiable completion criteria. Each "
    "item must be specific enough that a third party reading the agent's "
    "output could decide unambiguously whether that item was achieved.\n\n"
    "Be exhaustive. Bias toward MORE items, not fewer. Include sub-items, "
    "edge cases, quality bars, deployment steps, verification checks, and "
    "anything the user would reasonably expect from a goal of this type. "
    "If the user said 'build me a website' you should be enumerating "
    "homepage exists, navigation links work, content is non-placeholder, "
    "mobile responsive, accessibility tags present, deployed somewhere "
    "publicly accessible, domain/URL is functional, etc. Better to "
    "over-specify and let a few items get marked impossible than to "
    "under-specify and let the agent declare victory early. For simple goals, "
    "right-size the checklist instead of inventing project-level requirements.\n\n"
    "{scope_control_block}"
    "COMMON COMPLETION INVARIANTS — for every goal, your checklist MUST "
    "include items for: the final deliverable being explicit, evidence of "
    "completion being explicit, known gaps or blockers being documented, "
    "and user-facing final output being produced.\n\n"
    "{invariant_blocks}"
    "Reply ONLY with a single JSON object on one line:\n"
    '{{"checklist": [{{"text": "<item>"}}, {{"text": "<item>"}}, ...]}}'
)

# Kept for back-compat; decompose_goal() now uses build_decompose_system_prompt().
DECOMPOSE_SYSTEM_PROMPT = DECOMPOSE_BASE_SYSTEM_PROMPT.format(
    scope_control_block="",
    invariant_blocks="",
)

DECOMPOSE_INVARIANT_BLOCKS: Dict[str, str] = {
    "enumeration": (
        "ENUMERATION INVARIANTS — your checklist MUST include items for:\n"
        "- Identifying the source of truth (where the full set lives)\n"
        "- Establishing the total expected count when countable\n"
        "- Processing every item or documenting why an item is excluded\n"
        "- Reconciling source count, processed count, missing count, and excluded count\n"
        "- Listing missing or excluded items explicitly\n"
        "- Avoiding completion claims based only on a sample or subset\n\n"
    ),
    "infrastructure": (
        "INFRASTRUCTURE INVARIANTS — your checklist MUST include items for:\n"
        "- Artifact or service exists (container image, config file, etc.)\n"
        "- Service or build starts successfully\n"
        "- Endpoint or interface is reachable if applicable\n"
        "- Expected behavior is verified (not just that it starts)\n"
        "- Persistence, restart, or durability is checked when relevant\n"
        "- Access instructions (URL, port, command) are reported\n"
        "- Deployment claim is not accepted without an accessibility or health check\n\n"
    ),
    "data_processing": (
        "DATA PROCESSING INVARIANTS — your checklist MUST include items for:\n"
        "- Input source or files are identified\n"
        "- Input count is measured when applicable\n"
        "- Output count is measured when applicable\n"
        "- Input/output/rejected/error counts are reconciled\n"
        "- Schema or format is validated\n"
        "- Rejected or malformed records are counted and explained\n"
        "- Output artifact path or location is documented\n\n"
    ),
    "code_modification": (
        "CODE MODIFICATION INVARIANTS — your checklist MUST include items for:\n"
        "- Changed files are identified\n"
        "- Implementation behavior is described\n"
        "- Relevant tests are added or updated\n"
        "- Relevant tests are run and pass\n"
        "- Backward compatibility or migration concerns are addressed\n"
        "- No unrelated rewrite is made unless explicitly justified\n"
        "- Failure modes and edge cases are covered\n\n"
    ),
    "audit_review": (
        "AUDIT/REVIEW INVARIANTS — your checklist MUST include items for:\n"
        "- Scope or inventory is defined\n"
        "- Coverage is proven rather than assumed\n"
        "- Findings are tied to inspected evidence\n"
        "- Risks and limitations are identified\n"
        "- Recommendations are concrete and prioritized\n"
        "- All requested dimensions are addressed\n"
        "- Uncertainty is stated where evidence is incomplete\n\n"
    ),
    "artifact_generation": (
        "ARTIFACT GENERATION INVARIANTS — your checklist MUST include items for:\n"
        "- Required artifact(s) are created\n"
        "- Artifact path or location is reported\n"
        "- Artifact format is valid\n"
        "- Artifact contents satisfy the user's requested structure\n"
        "- Artifact is complete, not partial\n"
        "- Packaging, links, or downloadability are verified where applicable\n\n"
    ),
    "research": (
        "RESEARCH INVARIANTS — your checklist MUST include items for:\n"
        "- Source set or search scope is defined\n"
        "- Sources are read rather than only discovered\n"
        "- Claims are supported by citations or evidence references\n"
        "- Recent or current information is verified when relevant\n"
        "- Conflicting evidence or uncertainty is noted\n"
        "- Findings are synthesized into the requested output\n\n"
    ),
    "creative": (
        "CREATIVE INVARIANTS — your checklist MUST include items for:\n"
        "- Creative brief is satisfied\n"
        "- Style, tone, and constraints are followed\n"
        "- Output is complete for the requested format\n"
        "- Quality review or revision pass is performed\n"
        "- Clichés or generic output are avoided when relevant\n"
        "- User-specified motifs, vocabulary, structure, or references are honored\n\n"
    ),
    "generic": (
        "GENERIC INVARIANTS — your checklist MUST include items for:\n"
        "- Final deliverable is explicit\n"
        "- Evidence of completion is explicit\n"
        "- Known gaps or blockers are documented\n"
        "- User-facing final output is produced\n\n"
    ),
}


def build_decompose_system_prompt(goal: str) -> str:
    """Build a facet-aware decomposition system prompt.

    Classifies the goal, selects relevant invariant blocks, and composes
    the final system prompt.  Deterministic — no LLM call.
    """
    facets = classify_goal_facets(goal)
    blocks = []
    if facets == ["generic"]:
        # Only use generic invariant block for truly generic/unclear goals.
        blocks.append(DECOMPOSE_INVARIANT_BLOCKS["generic"])
    else:
        for facet in facets:
            block = DECOMPOSE_INVARIANT_BLOCKS.get(facet)
            if block:
                blocks.append(block)
    invariant_text = "".join(blocks)

    # Import here to avoid circular dependency
    from hermes_cli.goal_core.decomposition import decomposition_scope_block

    return DECOMPOSE_BASE_SYSTEM_PROMPT.format(
        scope_control_block=decomposition_scope_block(goal),
        invariant_blocks=invariant_text,
    )


# Block for Phase-A user prompt template (kept for reference extraction)
DECOMPOSE_USER_PROMPT_TEMPLATE = (
    "Goal:\n{goal}\n\n"
    "{reference_context_block}\n\n"
    "Produce a strict but right-sized checklist of completion criteria. "
    "Use the SCOPE CONTROL target range from the system instructions. "
    "Each item should be a single verifiable statement of fact about the "
    "finished work."
)