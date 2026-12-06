"""High-confidence credential-shape scanning.

Scope, deliberately narrow: this command looks only for credential
shapes that are recognisable with high confidence — private-key
headers, AWS access key IDs, GitHub tokens, OpenAI-style keys, and
generic ``api_key = ...`` style assignments.  It is **not** a
general PII scanner: email addresses, phone numbers, IBANs and card
numbers are out of scope (see the README roadmap), and a clean scan
means only "none of these credential shapes were found", never
"this file contains nothing sensitive".

Findings carry the rule name, the line number, the top-level field
the match was found in (when the line is a JSON object) and counts
per rule.  The matched value itself is never stored or printed —
not even masked — so a report can be pasted into an issue tracker
without leaking the very secrets it warns about.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .core import _iter_lines

# (rule name, pattern).  Specific key shapes run before the generic
# assignment rule, and spans claimed by a specific rule suppress a
# generic finding for the same value.
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("private_key_header",
     re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key",
     re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("github_token",
     re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"
                r"|\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("openai_key",
     re.compile(r"\bsk-(?!ant-)(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
]
_GENERIC_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|client[_-]?secret|access[_-]?token"
    r"|auth[_-]?token|secret|password|passwd)\b\s*[:=]\s*"
    r"[\"']?([^\s\"',}]{8,})"
)


def _field_for(line_text: str, matched: str) -> str | None:
    """Top-level field whose value contains *matched*, if any.

    Best effort: the line must parse as a JSON object; string values
    are searched directly, other values via their JSON serialisation
    (so a key nested one level down still attributes to its top-level
    field).  Returns None for non-object lines or no attribution.
    """
    try:
        record = json.loads(line_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(record, dict):
        return None
    for key, value in record.items():
        if isinstance(value, str):
            if matched in value:
                return key
        elif matched in json.dumps(value, ensure_ascii=False):
            return key
    return None


def _find_in_line(text: str) -> list[tuple[str, str]]:
    """Return ``(rule, matched_text)`` pairs found in one line.

    The matched text is used only for field attribution and overlap
    suppression inside this module; it never reaches the result.
    """
    found: list[tuple[str, str]] = []
    claimed: list[tuple[int, int]] = []

    def overlaps(start: int, end: int) -> bool:
        return any(start < c_end and c_start < end
                   for c_start, c_end in claimed)

    for rule, pattern in _RULES:
        for match in pattern.finditer(text):
            if not overlaps(*match.span()):
                found.append((rule, match.group(0)))
                claimed.append(match.span())
    for match in _GENERIC_ASSIGNMENT_RE.finditer(text):
        value_span = match.span(1)
        if not overlaps(*value_span):
            found.append(("generic_credential_assignment",
                          match.group(0)))
            claimed.append(match.span())
    return found


def scan_secrets(path: str) -> dict[str, Any]:
    """Scan every line of *path* for high-confidence credential shapes.

    Returns per-rule counts and a findings list of
    ``{line, rule, field}`` entries — never the matched values.
    """
    findings: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    lines_scanned = 0
    for number, raw in _iter_lines(path):
        if not raw.strip():
            continue
        lines_scanned += 1
        for rule, matched in _find_in_line(raw):
            counts[rule] = counts.get(rule, 0) + 1
            findings.append({"line": number, "rule": rule,
                             "field": _field_for(raw, matched)})
    findings.sort(key=lambda f: (f["line"], f["rule"]))
    return {
        "file": path,
        "lines_scanned": lines_scanned,
        "counts": dict(sorted(counts.items())),
        "total_findings": len(findings),
        "findings": findings,
        "complete": True,
        "ok": not findings,
    }
