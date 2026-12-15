"""Derived-view sanitizer for orama-system (closure rows C4 / CL-4).

Canonical gossip SQLite inventory and export live in Perpetua-Tools
``orchestrator/coordination/topology_hygiene.py``. This module never opens a
live coordination database. It classifies in-memory derived rows (recall-style
dicts, fleet event payloads, JSONL-shaped records) with the same vocabulary
and **fails closed** on unclassified topology.

Raw GossipBus history stays node-local. Callers must not persist
``export_portable_rows`` output next to the source database as a substitute
for the protected store.
"""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any, Literal

TopologyClass = Literal["opaque", "legacy_label", "no_topology", "unclassified"]

TOPOLOGY_FIELDS = ("worktree", "current_worktree")
LEGACY_REDACTED = "legacy-redacted"
OPAQUE_RE = re.compile(r"^ptp-[0-9a-f]{32}$")
# ``<branch or ?>@<absolute POSIX path | drive path | home-relative path>``.
_LEGACY_LABEL_RE = re.compile(r"^(?P<branch>[^@\s]*)@(?P<path>(?:/|~|[A-Za-z]:[\\/]).*)$")
_LEGACY_MENTION_RE = re.compile(r"@(?:/|~|[A-Za-z]:[\\/]|\\\\)")
_PLACEHOLDERS = frozenset({"", "?", "-", "ptp-unavailable", LEGACY_REDACTED})
_PRIVATE_PATH_RE = re.compile(
    r"(?:(?<![\w.-])/(?:home|Users|root)/|(?<![\w.-])/(?:private/)?(?:tmp|var/folders)/"
    r"|[A-Za-z]:[\\/]Users[\\/]|(?<![\w.-])\\\\Users\\\\"
    r"|(?<![\w.~-])~[a-zA-Z0-9_-]+(?:[/\\:]|$))",
    re.IGNORECASE,
)


class DerivedExportBlocked(Exception):
    """A derived row must not leave the node (unclassified or residual private path)."""


def _topology_values(payload: Mapping[str, Any]) -> list[Any]:
    """Collect topology field values from nested mappings and lists."""
    values: list[Any] = []
    pending: list[Any] = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            values.extend(item for key, item in value.items() if key in TOPOLOGY_FIELDS)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return values


def _classify_value(value: Any) -> TopologyClass:
    """Classify one topology field."""
    if value is None or (isinstance(value, str) and value.strip() in _PLACEHOLDERS):
        return "no_topology"
    if isinstance(value, str) and OPAQUE_RE.fullmatch(value.strip()):
        return "opaque"
    if isinstance(value, str) and _LEGACY_LABEL_RE.match(value.strip()):
        return "legacy_label"
    return "unclassified"


def classify_payload(payload: Any) -> TopologyClass:
    """Classify a derived payload. ``unclassified`` wins over ``legacy_label`` over ``opaque``."""
    if not isinstance(payload, dict):
        return "unclassified"
    classes = {_classify_value(value) for value in _topology_values(payload)}
    for rank in ("unclassified", "legacy_label", "opaque"):
        if rank in classes:
            return rank  # type: ignore[return-value]
    return "no_topology"


def _legacy_fragments(payload: dict[str, Any]) -> list[str]:
    """Return label, path and branch fragments to scrub, longest first."""
    fragments: set[str] = set()
    for value in _topology_values(payload):
        if not isinstance(value, str):
            continue
        match = _LEGACY_LABEL_RE.match(value.strip())
        if not match:
            continue
        fragments.add(value.strip())
        fragments.add(match.group("path"))
        branch = match.group("branch")
        if branch and branch not in {"?", "HEAD", "main", "master"}:
            fragments.add(branch)
    return sorted((item for item in fragments if item), key=len, reverse=True)


def _scrub(value: Any, fragments: list[str]) -> Any:
    """Redact topology references without mutating the input."""
    if isinstance(value, str):
        for fragment in fragments:
            if "@" not in fragment and not fragment.strip("/\\~"):
                continue
            if "@" in fragment or fragment.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", fragment):
                value = value.replace(fragment, LEGACY_REDACTED)
            else:
                value = re.sub(
                    rf"(?<![\w/.-]){re.escape(fragment)}(?![\w/.-])",
                    LEGACY_REDACTED,
                    value,
                )
        return value
    if isinstance(value, dict):
        return {(_scrub(k, fragments) if isinstance(k, str) else k): _scrub(v, fragments)
                for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(item, fragments) for item in value]
    return value


def _contains_pattern(value: Any, pattern: re.Pattern[str]) -> bool:
    """Search strings and mapping keys."""
    if isinstance(value, str):
        return bool(pattern.search(value))
    if isinstance(value, dict):
        return any(
            _contains_pattern(key, pattern) or _contains_pattern(item, pattern)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_pattern(item, pattern) for item in value)
    return False


def sanitize_topology(payload: Any) -> dict[str, Any] | None:
    """Return a copy with legacy topology removed, or None if unclassified."""
    topology_class = classify_payload(payload)
    if topology_class == "unclassified":
        return None
    result = copy.deepcopy(payload)
    if topology_class == "legacy_label":
        result = _scrub(result, _legacy_fragments(payload))
    if _contains_pattern(result, _LEGACY_MENTION_RE):
        return None
    return result


def portable_payload(payload: Any) -> dict[str, Any] | None:
    """Return an export-safe copy, or None when the row must be blocked (fail closed)."""
    sanitized = sanitize_topology(payload)
    if sanitized is None or _contains_pattern(sanitized, _PRIVATE_PATH_RE):
        return None
    return sanitized


def inventory_payloads(payloads: Iterable[Any]) -> dict[str, int]:
    """Count derived rows per topology class. Never returns stored values."""
    counts: dict[str, int] = {}
    for payload in payloads:
        topology_class = classify_payload(payload)
        counts[topology_class] = counts.get(topology_class, 0) + 1
    return counts


def export_portable_rows(payloads: Iterable[Any]) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
    """Sanitize derived rows. Unclassified rows increment ``blocked`` and are omitted."""
    rows = list(payloads)
    exported: list[dict[str, Any]] = []
    blocked = 0
    for payload in rows:
        safe = portable_payload(payload)
        if safe is None:
            blocked += 1
            continue
        exported.append(safe)
    return exported, blocked, inventory_payloads(rows)


def render_inventory(counts: Mapping[str, int]) -> str:
    """JSON counts only — never echo row bodies."""
    return json.dumps(dict(counts), sort_keys=True)
