"""Deterministic goal facet and decomposition-scope helpers."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List


# Patterns are compiled once. Each entry is a regex pattern string that is
# searched against the lowercased goal text.
FACET_PATTERNS: Dict[str, List[str]] = {
    "enumeration": [
        r"\bfind all\b", r"\blist all\b", r"\bcollect all\b", r"\bextract all\b",
        r"\benumerate all\b", r"\blist every\b", r"\bextract every\b",
        r"\bcatalog every\b", r"\bscrape all\b",
        r"\ball products\b", r"\ball pages\b", r"\ball entries\b", r"\ball records\b",
        r"\bevery item\b", r"\beach item\b",
        r"\bcomplete list\b", r"\bfull list\b", r"\bcomplete inventory\b",
        r"\bfull inventory\b", r"\bfull coverage\b",
        r"\bdirectory tree\b", r"\bsource.of.truth\b",
        r"\bcoverage of\b", r"\bhow many\b", r"\bcount of\b", r"\bcount all\b",
        r"\ball\s+(?:\w+\s+){0,3}functions?\b",
        r"\ball\s+(?:\w+\s+){0,3}methods?\b",
        r"\ball\s+(?:\w+\s+){0,3}files?\b",
        r"\ball\s+(?:\w+\s+){0,3}class(?:es)?\b",
        r"\bevery\s+(?:\w+\s+){0,3}functions?\b",
        r"\bevery\s+(?:\w+\s+){0,3}methods?\b",
        r"\bevery\s+(?:\w+\s+){0,3}files?\b",
        r"\bevery\s+(?:\w+\s+){0,3}class(?:es)?\b",
        r"\bscrape\b", r"\bcatalog\b", r"\binventory\b", r"\benumerate\b", r"\bcrawl\b",
    ],
    "infrastructure": [
        r"\bdeploy\b", r"\bdeployment\b", r"\bserver\b", r"\bservers\b",
        r"\bcontainer\b", r"\bcontainers\b", r"\bendpoint\b", r"\bendpoints\b",
        r"\bhosting\b", r"\bcloud\b", r"\bport\b", r"\bports\b",
        r"\bhealth check\b", r"\brestart\b", r"\bdocker\b", r"\bkubernetes\b",
        r"\bk8s\b", r"\bnginx\b", r"\breverse proxy\b", r"\bssl\b", r"\btls\b",
        r"\bdomain\b", r"\bdns\b", r"\bload balancer\b", r"\bautoscaling\b",
        r"\buptime\b", r"\baccessibility\b", r"\breachable\b",
        r"\bapi endpoint\b", r"\bweb server\b", r"\bdatabase server\b",
        r"\bwebsite\b", r"\bweb app\b", r"\bapplication\b",
        r"\blocalhost\b", r"\bpublic url\b", r"\brun locally\b",
        r"\bstart the service\b", r"\binstall and run\b",
        r"\bconfigure server\b", r"\bgithub actions\b", r"\bci/cd\b",
        r"\bworkflow\b", r"\bdockerfile\b", r"\bdocker compose\b",
        r"\bcloudflare\b", r"\bvercel\b", r"\bdeployment url\b",
        r"\bapi\b",
        r"\bservice\b", r"\bservices\b",
    ],
    "data_processing": [
        r"\bcsv\b", r"\bjson\b", r"\bjsonl\b", r"\bspreadsheet\b",
        r"\bdatabase\b", r"\bdataframe\b", r"\bdataset\b",
        r"\bdata processing\b", r"\bdata pipeline\b", r"\betl\b",
        r"\btransform\b", r"\bparsing\b", r"\bclean\b", r"\bcleaning\b",
        r"\bconvert\b", r"\bconversion\b", r"\bschema\b", r"\bbatch\b",
        r"\bdedup\b", r"\bdeduplicate\b", r"\breconcil\w*\b",
        r"\binput count\b", r"\boutput count\b", r"\brejected\b", r"\bmalformed\b",
        r"\bnormalize\b", r"\bnormaliz\w*\b", r"\bmigrate\b", r"\bmigration\b",
        r"\bimport\b", r"\bexport\b",
        r"\btable\b", r"\btables\b", r"\brecords?\b", r"\bfields?\b", r"\bcolumns?\b",
        r"\bparse\b", r"\bextract fields?\b", r"\bmerge\b", r"\bjoin\b",
        r"\bfilter\b", r"\bsort\b", r"\baggregate\b",
        r"\bvalidate data\b", r"\breconcile data\b",
        r"\.csv\b", r"\.json\b", r"\.jsonl\b",
        r"\brows?\b",
    ],
    "code_modification": [
        r"\bedit\b", r"\bmodify\b", r"\brefactor\b", r"\bimplement\b",
        r"\bfix\b", r"\bbug\b", r"\bfeature\b",
        r"\badd function\b", r"\badd method\b", r"\bchange behavior\b",
        r"\bupdate test\b", r"\bwrite code\b", r"\bwrite function\b",
        r"\bcode change\b", r"\bpull request\b", r"\bcommit\b",
        r"\brepository\b", r"\brepo\b", r"\bsource code\b", r"\bcodebase\b",
        r"\bpython file\b", r"\bjavascript\b", r"\btypescript\b",
        r"\bpatch\b", r"\bchange\b", r"\bupdate\b", r"\badd support\b",
        r"\badd a command\b", r"\badd a flag\b", r"\badd a field\b",
        r"\badd tests?\b", r"\bfix tests?\b", r"\bfailing test\b",
        r"\bapi behavior\b", r"\bsource file\b",
        r"\.py\b", r"\.ts\b", r"\.js\b", r"\.tsx\b",
        r"\bfunction\b", r"\bclass\b", r"\bmodule\b", r"\bpackage\b",
        r"\bimport\b", r"\bcli\b",
        r"\bgoals\.py\b", r"\bhermes\b",
    ],
    "audit_review": [
        r"\baudit\b", r"\breview\b", r"\banalyze\b", r"\banalyse\b",
        r"\bevaluate\b", r"\bscore\b", r"\brank\b", r"\binspect\b",
        r"\bcoverage\b", r"\brisk\b", r"\brecommend\b", r"\bimprovement\b",
        r"\bcomparison\b", r"\bcompare\b", r"\bassess\b", r"\bassessment\b",
        r"\bgap analysis\b", r"\bsecurity review\b", r"\bcode review\b",
        r"\bperformance review\b",
        r"\bthoroughly analyze\b", r"\bdetailed analysis\b", r"\breflect\b",
        r"\bcritique\b", r"\brisks\b", r"\bbenefits\b", r"\bquality impact\b",
        r"\brecommendations\b", r"\bfeasibility\b", r"\bverify\b", r"\bvalidate\b",
        r"\bassess whether\b", r"\breview implementation\b",
    ],
    "artifact_generation": [
        r"\bcreate a zip\b", r"\bcreate a csv\b", r"\bcreate a json\b",
        r"\bcreate a report\b", r"\bcreate a doc\b",
        r"\bgenerate a\b", r"\bproduce a\b", r"\bbuild a file\b",
        r"\boutput file\b", r"\bdeliverable\b", r"\bdownload\b", r"\bexport file\b",
        r"\bmarkdown file\b", r"\bpdf\b", r"\bdocx\b",
        r"\bslide deck\b", r"\bpresentation\b",
        r"\bpackage the files\b", r"\bsave the output\b",
        r"\bwrite the report\b", r"\bcreate the document\b", r"\bgenerate the patch\b",
        r"\bzip file\b", r"\bfull files\b", r"\bpatch file\b",
        r"\bmd file\b",
        r"\bwrite a report\b", r"\bcreate a report\b",
        r"\bgenerate a report\b", r"\bproduce a report\b",
        r"\bsave\b.*\breport\b", r"\breport file\b",
        r"\bcreate an?\s+(?:\w+\s+){1,4}report\b",
        r"\bproduce an?\s+(?:\w+\s+){1,4}report\b",
        r"\bwrite an?\s+(?:\w+\s+){1,4}report\b",
        r"\bgenerate an?\s+(?:\w+\s+){1,4}report\b",
        r"\bpackage (?:the )?(?:relevant |all )?files\b",
        r"\bbundle (?:the )?(?:relevant |all )?files\b",
        r"\bzip (?:the )?(?:relevant |all )?files\b",
        r"\bdiff\b", r"\bmarkdown\b",
        r"\bdocument\b",
        r"\.md\b", r"\.pdf\b", r"\.docx\b",
    ],
    "research": [
        r"\bresearch\b", r"\bliterature\b", r"\bsurvey\b", r"\binvestigate\b",
        r"\bfind information\b", r"\bgather information\b",
        r"\bcitation\b", r"\bcite\b", r"\bcitations\b", r"\bcite sources\b",
        r"\bsources\b", r"\breference\b", r"\bsummarize findings\b",
        r"\bmarket research\b", r"\bproduct research\b",
        r"\bcompetitive analysis\b", r"\bstate of the art\b",
        r"\blook up\b", r"\bweb search\b", r"\bsearch the web\b",
        r"\bpapers\b", r"\bofficial docs\b", r"\brelease notes\b",
        r"\bchangelog\b", r"\bbest practices\b",
        r"\bsearch\b",
        r"\bdocs\b", r"\bdocumentation\b",
        r"\blatest\b.*\b(?:docs|documentation|sources|release notes|changelog|best practices|api)\b",
        r"\bcurrent\b.*\b(?:docs|documentation|sources|release notes|changelog|best practices|api)\b",
        r"\brecent\b.*\b(?:docs|documentation|sources|release notes|changelog|best practices|api)\b",
        r"\blatest\b.*\b(?:docs|documentation|sources|release notes|changelog|best practices|api)\b",
    ],
    "creative": [
        r"\bwrite lyrics\b", r"\bwrite a song\b", r"\bwrite a story\b",
        r"\bwrite a poem\b", r"\bbrainstorm names\b", r"\bbrainstorm concepts\b",
        r"\bbrainstorm ideas\b", r"\bbrainstorm album\b",
        r"\balbum concept\b", r"\btrack concept\b",
        r"\bmusic style\b", r"\bvisual style\b", r"\bbrand name\b",
        r"\bfiction\b", r"\bscreenplay\b", r"\bstoryboard\b",
        r"\bcreative brief\b", r"\bconcept art\b",
    ],
}

_FACET_PATTERNS = FACET_PATTERNS
_FACET_COMPILED: Dict[str, List[re.Pattern]] = {
    facet: [re.compile(p) for p in patterns]
    for facet, patterns in FACET_PATTERNS.items()
}
_FACET_ORDER: List[str] = [
    "enumeration",
    "infrastructure",
    "data_processing",
    "code_modification",
    "audit_review",
    "artifact_generation",
    "research",
    "creative",
    "generic",
]
_RESEARCH_FRESHNESS_TERMS = re.compile(r"\b(?:latest|current|recent)\b", re.IGNORECASE)
_RESEARCH_CONTEXT_WORDS = re.compile(
    r"\b(?:docs|documentation|sources|papers|release notes|changelog|"
    r"best practices|api|web|search|literature|survey|investigate|"
    r"cite|citation|reference)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DecompositionScopeControl:
    """Deterministic bounds for right-sized Phase-A decomposition."""

    scope: str
    min_items: int
    max_items: int
    guidance: str


def classify_goal_facets(goal: str) -> List[str]:
    """Return an ordered deterministic facet classification for a goal."""
    goal_lower = goal.lower()
    goal_norm = goal_lower.replace("-", " ").replace("_", " ")
    matched = []
    for facet in _FACET_ORDER:
        if facet == "generic":
            continue
        patterns = _FACET_COMPILED.get(facet, [])
        if any(p.search(goal_lower) or p.search(goal_norm) for p in patterns):
            if facet == "research" and not any(
                p.search(goal_lower) for p in patterns
                if p.pattern not in (
                    r"\blatest\b", r"\bcurrent\b", r"\brecent\b",
                )
            ):
                if _RESEARCH_FRESHNESS_TERMS.search(goal_lower):
                    if not _RESEARCH_CONTEXT_WORDS.search(goal_lower):
                        continue
            matched.append(facet)
    if not matched:
        return ["generic"]
    return matched


def facet_matches(goal: str, facet: str) -> List[str]:
    """Return matching facet pattern strings for tests and diagnostics."""
    goal_lower = goal.lower()
    patterns = FACET_PATTERNS.get(facet, [])
    return [pattern for pattern in patterns if re.search(pattern, goal_lower)]


_COMPLEX_SCOPE_PATTERNS = [
    re.compile(r"\b(?:audit|review|refactor|migrate|integration|gateway|harness|architecture)\b", re.IGNORECASE),
    re.compile(r"\b(?:implement|build|create|design|ship|deploy|release)\b", re.IGNORECASE),
    re.compile(r"\b(?:tests?|verification|coverage|security|reliability|observability)\b", re.IGNORECASE),
]
_SIMPLE_SCOPE_PATTERNS = [
    re.compile(r"^\s*(?:say|tell|answer|reply|respond)\b", re.IGNORECASE),
    re.compile(r"^\s*(?:what is|who is|when is|where is)\b", re.IGNORECASE),
    re.compile(r"\b(?:hello|thanks|thank you)\b", re.IGNORECASE),
]


def decomposition_scope_control(goal: str) -> DecompositionScopeControl:
    """Classify a goal into simple, medium, or complex decomposition bounds."""
    text = (goal or "").strip()
    words = re.findall(r"\b\w+\b", text)
    facets = [facet for facet in classify_goal_facets(text) if facet != "generic"]
    if (
        len(words) >= 24
        or len(facets) >= 2
        or any(pattern.search(text) for pattern in _COMPLEX_SCOPE_PATTERNS)
    ):
        return DecompositionScopeControl(
            scope="complex",
            min_items=8,
            max_items=24,
            guidance=(
                "Use a detailed checklist because the goal spans multiple "
                "steps, artifacts, integrations, verification surfaces, or risk areas."
            ),
        )
    if len(words) <= 8 and any(pattern.search(text) for pattern in _SIMPLE_SCOPE_PATTERNS):
        return DecompositionScopeControl(
            scope="simple",
            min_items=2,
            max_items=5,
            guidance=(
                "Use a compact checklist. Do not expand trivial response tasks "
                "into broad project-management, deployment, or audit criteria."
            ),
        )
    return DecompositionScopeControl(
        scope="medium",
        min_items=5,
        max_items=12,
        guidance=(
            "Use a normal checklist with enough detail to verify the requested "
            "work without adding speculative requirements outside the user's goal."
        ),
    )


def decomposition_scope_block(goal: str) -> str:
    """Render prompt guidance for the deterministic scope control."""
    control = decomposition_scope_control(goal)
    return (
        "SCOPE CONTROL — right-size the checklist for this goal.\n"
        f"- Scope: {control.scope}\n"
        f"- Target item count: {control.min_items} to {control.max_items}\n"
        f"- Guidance: {control.guidance}\n"
        "- Never add unrelated deployment, architecture, testing, or audit criteria "
        "unless they are implied by the user's goal or selected invariant blocks.\n\n"
    )



# ─────────────────────────────────────────────────────────────────────────────
# Reference resolution (moved from hermes_cli.goals)
# ─────────────────────────────────────────────────────────────────────────────

import json as _json
import re as _re
from pathlib import Path as _Path
from typing import Any, Dict, List, Optional, Set

try:
    import httpx as _httpx
    _HTTPX_AVAILABLE = True
except ImportError:
    _HTTPX_AVAILABLE = False

from hermes_cli.goal_core.types import GoalReference, GoalReferenceContext
from hermes_cli.goal_core.sanitization import sanitize_evidence_packet_text, truncate


_DECOMPOSE_CONTEXT_MAX_REFS = 6
_DECOMPOSE_CONTEXT_MAX_FILE_BYTES = 512_000
_DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF = 16_000
_DECOMPOSE_CONTEXT_MAX_TOTAL_CHARS = 48_000
_DECOMPOSE_CONTEXT_HTTP_TIMEOUT = 6.0

_GOAL_URL_RE = _re.compile(r"https?://[\w\-._~:/?#\[\]@!$&'()*+,;=%]+", _re.IGNORECASE)
_GOAL_BRACKET_RE = _re.compile(r"\[([^\]\n]{1,300})\]")

# Build path regex via concatenation to avoid triple-quote escape issues
_PATH_PART1 = r"(?:[/~]|[.]{1,2}/)" + r"[^\s\]\)\"'<>`]+"
_PATH_PART2 = r"(?:[\w.@-]+/)+[\w.@ -]+[.][A-Za-z0-9]{1,12}"
_PATH_EXT = r"md|markdown|txt|rst|json|jsonl|ya?ml|toml|ini|cfg|conf|py|js|jsx|ts|tsx|go|rs|java|kt|swift|c|cc|cpp|h|hpp|cs|rb|php|sh|sql|csv|tsv|html|css|xml|pdf|docx|xlsx|pptx"
_PATH_PART3 = r"[\w.@-]+[.](" + _PATH_EXT + r")"
_GOAL_PATH_RE = _re.compile(r"(?<![\w:])(?:" + _PATH_PART1 + r"|" + _PATH_PART2 + r"|" + _PATH_PART3 + r")")

_SENSITIVE_GOAL_REF_PARTS: tuple = (
    ".env", ".ssh", ".gnupg", "id_rsa", "id_dsa", "id_ed25519",
    "credentials", "credential", "secrets", "secret", "token", "apikey",
    "api_key", "password",
)


def _resolve_goal_file_reference(raw_path: str, *, cwd: Optional[str] = None) -> GoalReference:
    """Resolve a file path reference."""
    original = raw_path
    try:
        resolved = _Path(raw_path).expanduser().resolve()
        if not resolved.exists():
            return GoalReference("file", original, "unavailable", error="file not found")
        if not resolved.is_file():
            return GoalReference("file", original, "unavailable", error="not a file")
        parts = resolved.parts
        if any(p in _SENSITIVE_GOAL_REF_PARTS for p in parts):
            return GoalReference("file", original, "blocked", error="sensitive path is not read during goal decomposition")
        byte_count = resolved.stat().st_size
        if byte_count > _DECOMPOSE_CONTEXT_MAX_FILE_BYTES:
            return GoalReference(
                "file", original, "resolved", summary="",
                content=f"[File too large: {byte_count:,} bytes, max {_DECOMPOSE_CONTEXT_MAX_FILE_BYTES:,}]",
            )
        try:
            text = resolved.read_text(encoding="utf-8", errors="replace")
            safe_text = sanitize_evidence_packet_text(truncate(text, _DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF))
            return GoalReference("file", original, "resolved", content=safe_text)
        except Exception as exc:
            return GoalReference("file", original, "unavailable", error=f"read error: {type(exc).__name__}: {exc}")
    except Exception as exc:
        return GoalReference("file", original, "unavailable", error=f"invalid path: {type(exc).__name__}")


def _resolve_goal_url_reference(url: str) -> GoalReference:
    """Resolve a URL reference."""
    original = url
    url = url.strip()
    if not _GOAL_URL_RE.match(url):
        return GoalReference("url", original, "unavailable", error="url validation failed")
    try:
        if not _HTTPX_AVAILABLE:
            return GoalReference("url", original, "unavailable", error="httpx not installed")
        headers = {"User-Agent": "HermesGoalReferenceResolver/1.0"}
        with _httpx.timeout(_DECOMPOSE_CONTEXT_HTTP_TIMEOUT):
            response = _httpx.get(url, headers=headers, follow_redirects=True)
        response.raise_for_status()
        content_type = response.headers.get("content-type", "")
        if "text/" in content_type or "application/json" in content_type:
            text = response.text
        else:
            return GoalReference("url", original, "resolved", summary="[Binary content]")
        safe_text = sanitize_evidence_packet_text(truncate(text, _DECOMPOSE_CONTEXT_MAX_CHARS_PER_REF))
        return GoalReference("url", original, "resolved", content=safe_text)
    except Exception as exc:
        return GoalReference("url", original, "unavailable", error=f"fetch failed: {type(exc).__name__}: {exc}")


def _resolve_goal_named_reference(name: str) -> GoalReference:
    """Resolve a named/bracket reference."""
    return GoalReference(
        "named", name, "resolved",
        summary=f"[Named reference: {name}]",
    )


def build_goal_reference_context(goal: str, *, cwd: Optional[str] = None) -> GoalReferenceContext:
    """Build a GoalReferenceContext from a goal string."""
    refs: List[GoalReference] = []
    seen: Set[str] = set()
    for raw in _GOAL_BRACKET_RE.findall(goal):
        if raw in seen:
            continue
        seen.add(raw)
        if len(refs) >= _DECOMPOSE_CONTEXT_MAX_REFS:
            break
        original = raw
        raw = raw.strip()
        if not raw:
            continue
        if _GOAL_URL_RE.match(raw) or raw.startswith("http"):
            ref = _resolve_goal_url_reference(raw)
        elif _GOAL_PATH_RE.search(raw) or raw.startswith("."):
            ref = _resolve_goal_file_reference(raw, cwd=cwd)
        else:
            ref = _resolve_goal_named_reference(raw)
        refs.append(ref)
        if len(refs) >= _DECOMPOSE_CONTEXT_MAX_REFS:
            break
    return GoalReferenceContext(refs)
# Back-compat private aliases for hermes_cli.goals.
_facet_matches = facet_matches
_decomposition_scope_block = decomposition_scope_block
