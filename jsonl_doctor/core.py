"""Core analysis routines for jsonl-doctor.

Every function takes a filesystem path, streams the file line by line
(so large datasets never need to fit in memory), and returns plain
dictionaries that the CLI can render as text or JSON.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from typing import Any

from .simhash import candidate_pairs, cross_candidates, similarity, simhash

# Type names accepted in schema spec files, mapped to predicates.
# Note: ``bool`` is a subclass of ``int`` in Python, so the numeric
# predicates explicitly exclude booleans.
_TYPE_CHECKS = {
    "str": lambda v: isinstance(v, str),
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "float": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "bool": lambda v: isinstance(v, bool),
    "list": lambda v: isinstance(v, list),
    "dict": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
    "any": lambda v: True,
}


def _iter_raw(path: str):
    """Yield ``(line_number, raw_bytes)`` pairs, 1-based.

    Reading bytes (rather than text) lets callers hash the exact
    bytes a scan consumed — the manifest's file fingerprint is taken
    from these bytes during the scan itself, never by re-reading the
    file afterwards.
    """
    with open(path, "rb") as handle:
        for number, raw in enumerate(handle, start=1):
            yield number, raw


def _decode_line(raw_bytes: bytes) -> str:
    """Decode one raw line: UTF-8 (BOM-tolerant), newline stripped.

    ``utf-8-sig`` removes a byte-order mark at the start of the file;
    stripping ``\\r`` after ``\\n`` makes CRLF files behave exactly
    like LF files.  Note that ``json.loads`` keeps the *last* value
    when an object repeats a key, which is therefore also what every
    check in this package sees.
    """
    return raw_bytes.decode("utf-8-sig").rstrip("\n").rstrip("\r")


def _iter_lines(path: str):
    """Yield ``(line_number, raw_line)`` pairs, 1-based, newline stripped."""
    for number, raw in _iter_raw(path):
        yield number, _decode_line(raw)


def check_file(path: str) -> dict[str, Any]:
    """Validate that every non-blank line of *path* parses as JSON."""
    total = blank = valid = 0
    errors: list[dict[str, Any]] = []
    for number, raw in _iter_lines(path):
        total += 1
        if not raw.strip():
            blank += 1
            continue
        try:
            json.loads(raw)
            valid += 1
        except json.JSONDecodeError as exc:
            errors.append({"line": number, "error": str(exc)})
    return {
        "file": path,
        "total_lines": total,
        "blank_lines": blank,
        "valid_lines": valid,
        "bad_lines": len(errors),
        "errors": errors,
        "complete": True,
        "ok": not errors,
    }


def load_schema(path: str) -> dict[str, Any]:
    """Load and sanity-check a schema spec file.

    Spec format::

        {"required": ["id", "text"],
         "types": {"id": "int", "text": "str", "score": "float"}}

    Raises ``ValueError`` for unknown type names so typos in the spec
    fail loudly instead of silently passing every record.
    """
    spec, _sha = load_schema_fingerprint(path)
    return spec


def load_schema_fingerprint(path: str) -> tuple[dict[str, Any], str]:
    """Load a schema spec and return ``(spec, sha256_of_bytes_read)``.

    The fingerprint is taken over the exact bytes read here, so a
    manifest can pin the spec that was actually in force.
    """
    with open(path, "rb") as handle:
        data = handle.read()
    spec = json.loads(data.decode("utf-8-sig"))
    for name in spec.get("types", {}).values():
        if name not in _TYPE_CHECKS:
            raise ValueError(f"unknown type name in schema: {name!r}")
    return spec, hashlib.sha256(data).hexdigest()


def check_schema(path: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Check each JSON object line of *path* against *spec*."""
    required = spec.get("required", [])
    types = spec.get("types", {})
    checked = skipped = 0
    violations: list[dict[str, Any]] = []
    for number, raw in _iter_lines(path):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError as exc:
            violations.append(
                {"line": number, "field": None, "problem": f"invalid JSON: {exc}"}
            )
            continue
        if not isinstance(record, dict):
            skipped += 1
            violations.append(
                {"line": number, "field": None, "problem": "line is not a JSON object"}
            )
            continue
        checked += 1
        for field in required:
            if field not in record:
                violations.append(
                    {"line": number, "field": field, "problem": "missing required field"}
                )
        for field, type_name in types.items():
            if field in record and not _TYPE_CHECKS[type_name](record[field]):
                violations.append(
                    {
                        "line": number,
                        "field": field,
                        "problem": f"expected {type_name}, got {type(record[field]).__name__}",
                    }
                )
    return {
        "file": path,
        "records_checked": checked,
        "records_skipped": skipped,
        "violations": violations,
        "violation_count": len(violations),
        "complete": True,
        "ok": not violations,
    }


def _canonical(raw: str) -> str:
    """Canonical form of a line for exact-duplicate comparison.

    JSON objects are re-serialised with sorted keys so that key order
    does not hide a duplicate; anything unparseable falls back to the
    stripped raw text.
    """
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return raw.strip()
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def parse_field_path(path: str) -> list[tuple[str, bool]]:
    """Parse a field path into ``(name, is_wildcard)`` segments.

    Syntax: dot-separated field names; a segment may end in ``[*]``
    to fan out over every element of a list, and a bare ``[*]``
    segment fans out over the current node itself.  Examples:
    ``question``, ``meta.prompt``, ``messages[*].content``.
    """
    segments: list[tuple[str, bool]] = []
    for part in path.split("."):
        if part.endswith("[*]"):
            segments.append((part[:-3], True))
        elif part == "[*]":
            segments.append(("", True))
        elif part:
            segments.append((part, False))
        else:
            raise ValueError(f"empty segment in field path: {path!r}")
    return segments


def extract_texts(record: Any, segments: list[tuple[str, bool]]) -> list[str]:
    """All string values of *record* reachable via parsed *segments*.

    Non-dict nodes under a named segment, non-list nodes under a
    wildcard, missing keys and non-string leaves are silently passed
    over — callers treat "no strings extracted" as a skipped record
    and count it, which is the documented handling rule.
    """
    current: list[Any] = [record]
    for name, wildcard in segments:
        nxt: list[Any] = []
        for node in current:
            if name:
                if not isinstance(node, dict) or name not in node:
                    continue
                value = node[name]
            else:
                value = node
            if wildcard:
                if isinstance(value, list):
                    nxt.extend(value)
            else:
                nxt.append(value)
        current = nxt
    return [v for v in current if isinstance(v, str)]


def normalize_text(text: str) -> str:
    """Normalise text for the contamination "normalized exact" layer.

    Rules, in order: Unicode case-folding; drop every punctuation
    character (Unicode category P); collapse each whitespace run to a
    single space; strip the ends.  Two texts that differ only in
    capitalisation, punctuation or spacing normalise to the same
    string.
    """
    folded = text.casefold()
    kept = "".join(ch for ch in folded
                   if not unicodedata.category(ch).startswith("P"))
    return re.sub(r"\s+", " ", kept).strip()


#: Hard cap on banding candidate pairs per scan.  Beyond this the
#: scan reports itself incomplete instead of silently truncating —
#: a partial near-duplicate list presented as complete would be a
#: false "clean" result.
MAX_CANDIDATE_PAIRS = 1_000_000


def _near_pairs(fingerprints: list[tuple[int, int]], threshold: float,
                exact_lines: set[int]) -> tuple[list[dict[str, Any]], bool]:
    """Verified near-duplicate pairs from ``(line, fingerprint)`` entries.

    Candidate pairs come from SimHash banding (see
    :func:`jsonl_doctor.simhash.candidate_pairs`), which is a
    guaranteed superset of the pairs a brute-force scan would accept;
    every candidate is then verified with the exact similarity.
    Pairs whose lines are both already in an exact-duplicate group
    are skipped — they are reported in the exact section instead.

    Returns ``(pairs, complete)``; ``complete`` is False when the
    candidate set exceeded :data:`MAX_CANDIDATE_PAIRS`, in which case
    ``pairs`` is empty and the caller must not present the scan as
    finished.
    """
    fps = [fp for _number, fp in fingerprints]
    candidates = candidate_pairs(fps, threshold)
    if len(candidates) > MAX_CANDIDATE_PAIRS:
        return [], False
    near: list[dict[str, Any]] = []
    for i, j in sorted(candidates):
        line_a, fp_a = fingerprints[i]
        line_b, fp_b = fingerprints[j]
        if line_a in exact_lines and line_b in exact_lines:
            continue  # already reported as an exact duplicate pair
        sim = similarity(fp_a, fp_b)
        if sim >= threshold:
            near.append({"lines": [line_a, line_b],
                         "similarity": round(sim, 4)})
    near.sort(key=lambda pair: pair["lines"])
    return near, True


def find_dupes(path: str, threshold: float = 0.9, field: str | None = None,
               tokenize_mode: str = "auto") -> dict[str, Any]:
    """Find exact duplicates and SimHash near-duplicates in *path*.

    By default each record is fingerprinted on its canonical JSON
    form.  With *field* (a field name or path such as
    ``messages[*].content``, see :func:`parse_field_path`), only the
    extracted string values are fingerprinted — two records that
    differ in an ``id`` or metadata field but carry the same text
    are then (correctly) duplicates.  Lines where the path yields no
    string (missing field, non-string leaf, unparseable line) are
    skipped and counted in ``skipped_lines``.  If a field is named
    but no line yields a usable value at all, the result is marked
    incomplete (``complete: False`` with an ``incomplete_reason``)
    rather than reported as duplicate-free — a misspelled field
    name must never look like a clean scan.
    """
    entries: list[tuple[int, str]] = []  # (line number, text to fingerprint)
    skipped = 0
    segments = parse_field_path(field) if field is not None else None
    for number, raw in _iter_lines(path):
        if not raw.strip():
            continue
        if segments is None:
            entries.append((number, _canonical(raw)))
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            skipped += 1
            continue
        texts = extract_texts(record, segments)
        if not texts:
            skipped += 1
            continue
        entries.extend((number, text) for text in texts)

    groups: dict[str, list[int]] = {}
    for number, text in entries:
        groups.setdefault(text, []).append(number)
    exact = [
        {"lines": lines, "count": len(lines)}
        for lines in groups.values()
        if len(lines) > 1
    ]
    exact.sort(key=lambda group: group["lines"][0])
    exact_lines = {n for group in exact for n in group["lines"]}

    incomplete_reason: str | None = None
    if segments is not None and not entries:
        # A named field that yields no usable value on any line is
        # almost always a misspelled field name.  Reporting "no
        # duplicates" here would be a false pass, so the scan counts
        # as incomplete instead.
        incomplete_reason = (
            f"no usable values extracted from field '{field}' — "
            f"check the field name")

    fingerprints = [(number, simhash(text, tokenize_mode))
                    for number, text in entries]
    near, scan_complete = _near_pairs(fingerprints, threshold, exact_lines)
    if not scan_complete and incomplete_reason is None:
        incomplete_reason = (
            f"near-duplicate candidate pairs exceeded the cap of "
            f"{MAX_CANDIDATE_PAIRS}")
    complete = scan_complete and incomplete_reason is None
    return {
        "file": path,
        "field": field,
        "records": len(entries),
        "skipped_lines": skipped,
        "exact_duplicates": exact,
        "near_duplicates": near,
        "complete": complete,
        "incomplete_reason": incomplete_reason,
        "ok": complete and not exact and not near,
    }


def _type_name(value: Any) -> str:
    """Schema type name for a decoded JSON value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return "any"  # pragma: no cover - json.loads cannot produce other types


def infer_schema(path: str) -> dict[str, Any]:
    """Infer a schema spec from the data itself.

    Streams *path* once and records, for every top-level field, the set
    of observed types and in how many object records the field occurs.
    Fields present in every record become ``required``; a field whose
    values mix only ``int`` and ``float`` is typed ``number``, and a
    field with heterogeneous types falls back to ``any``.  The result
    is a spec dict directly usable with :func:`check_schema`, plus a
    ``field_stats`` section with occurrence rates.
    """
    records = 0
    order: list[str] = []
    present: dict[str, int] = {}
    seen_types: dict[str, set[str]] = {}
    for _number, raw in _iter_lines(path):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        records += 1
        for field, value in record.items():
            if field not in present:
                order.append(field)
                present[field] = 0
                seen_types[field] = set()
            present[field] += 1
            seen_types[field].add(_type_name(value))

    types: dict[str, str] = {}
    field_stats: dict[str, Any] = {}
    for field in order:
        observed = seen_types[field]
        if len(observed) == 1:
            resolved = next(iter(observed))
        elif observed == {"int", "float"}:
            resolved = "number"
        else:
            resolved = "any"
        types[field] = resolved
        field_stats[field] = {
            "type": resolved,
            "present_in": present[field],
            "occurrence_rate": round(present[field] / records, 4) if records else 0.0,
        }
    required = [f for f in order if records and present[f] == records]
    return {"required": required, "types": types, "field_stats": field_stats,
            "records_seen": records}


def full_report(path: str, spec: dict[str, Any] | None = None,
                threshold: float = 0.9,
                tokenize_mode: str = "auto") -> dict[str, Any]:
    """Run every check in a single streaming pass over *path*.

    The file is read exactly once, line by line, and its SHA-256 is
    accumulated from the very bytes the scan reads — a manifest built
    on this report therefore pins the data that was actually checked,
    not a later re-read.  Per-record state retained for duplicate
    detection is one canonical-form hash plus one 64-bit fingerprint
    per record; line lengths are also retained (one integer per line)
    for the statistics section.  Whole lines are held in memory one
    at a time, so a single extremely long line spikes memory by its
    own size — there is no enforced per-line cap.

    Returns per-section results plus a verdict: ``FAIL`` if any
    section fails, ``WARN`` if only near-duplicates were found,
    ``INCOMPLETE`` if the near-duplicate candidate cap was hit,
    otherwise ``PASS``.
    """
    total = blank = valid = bad = parsed_objects = 0
    errors: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    field_counts: dict[str, int] = {}
    lengths: list[int] = []
    canonical_lines: dict[str, list[int]] = {}
    fingerprints: list[tuple[int, int]] = []
    file_digest = hashlib.sha256()
    bytes_read = 0

    required = spec.get("required", []) if spec else []
    spec_types = spec.get("types", {}) if spec else {}

    for number, raw_bytes in _iter_raw(path):
        file_digest.update(raw_bytes)
        bytes_read += len(raw_bytes)
        raw = _decode_line(raw_bytes)
        total += 1
        if not raw.strip():
            blank += 1
            continue
        lengths.append(len(raw))
        try:
            record = json.loads(raw)
            valid += 1
            canonical = json.dumps(record, sort_keys=True, ensure_ascii=False)
        except json.JSONDecodeError as exc:
            bad += 1
            record = None
            errors.append({"line": number, "error": str(exc)})
            if spec:
                violations.append(
                    {"line": number, "field": None,
                     "problem": f"invalid JSON: {exc}"}
                )
            # Unparseable lines still take part in duplicate detection,
            # keyed by their raw text, mirroring the standalone command.
            canonical = raw.strip()
        digest = hashlib.md5(canonical.encode("utf-8")).hexdigest()
        canonical_lines.setdefault(digest, []).append(number)
        fingerprints.append((number, simhash(canonical, tokenize_mode)))
        if isinstance(record, dict):
            parsed_objects += 1
            for key in record:
                field_counts[key] = field_counts.get(key, 0) + 1
            if spec:
                for field in required:
                    if field not in record:
                        violations.append(
                            {"line": number, "field": field,
                             "problem": "missing required field"}
                        )
                for field, type_name in spec_types.items():
                    if field in record and not _TYPE_CHECKS[type_name](record[field]):
                        violations.append(
                            {"line": number, "field": field,
                             "problem": f"expected {type_name}, "
                                        f"got {type(record[field]).__name__}"}
                        )

    exact = [
        {"lines": lines, "count": len(lines)}
        for lines in canonical_lines.values()
        if len(lines) > 1
    ]
    exact.sort(key=lambda group: group["lines"][0])
    exact_lines = {n for group in exact for n in group["lines"]}
    near, dupes_complete = _near_pairs(fingerprints, threshold, exact_lines)

    if lengths:
        length_stats = {"min": min(lengths), "max": max(lengths),
                        "avg": round(sum(lengths) / len(lengths), 2)}
    else:
        length_stats = {"min": 0, "max": 0, "avg": 0.0}

    sections = {
        "check": "FAIL" if bad else "PASS",
        "schema": ("SKIPPED" if spec is None
                   else "FAIL" if violations else "PASS"),
        "dupes": ("INCOMPLETE" if not dupes_complete
                  else "FAIL" if exact else "WARN" if near else "PASS"),
        "stats": "PASS",
    }
    if not dupes_complete:
        verdict = "INCOMPLETE"
    elif "FAIL" in sections.values():
        verdict = "FAIL"
    elif "WARN" in sections.values():
        verdict = "WARN"
    else:
        verdict = "PASS"

    return {
        "file": path,
        "bytes": bytes_read,
        "sha256": file_digest.hexdigest(),
        "complete": dupes_complete,
        "check": {"total_lines": total, "blank_lines": blank,
                  "valid_lines": valid, "bad_lines": bad, "errors": errors},
        "schema": {"records_checked": parsed_objects,
                   "violations": violations,
                   "violation_count": len(violations)},
        "dupes": {"records": len(fingerprints),
                  "exact_duplicates": exact, "near_duplicates": near},
        "stats": {"field_counts": dict(sorted(field_counts.items())),
                  "line_length_chars": length_stats},
        "sections": sections,
        "verdict": verdict,
        "ok": verdict == "PASS" or verdict == "WARN",
    }


def _load_units(path: str, segments: list[tuple[str, bool]] | None,
                tokenize_mode: str) -> tuple[list[dict[str, Any]], int, int]:
    """Load comparison units from one side of a contamination check.

    Returns ``(units, records, skipped)``.  A unit is one comparable
    text: with a field path, every string extracted from a record is
    a unit; without one, the unit is the record's canonical JSON
    (and its raw form is the raw line).  Records that yield no unit
    (missing field, non-string leaf, unparseable line when a field
    path is in force) are counted in ``skipped``.
    """
    units: list[dict[str, Any]] = []
    records = skipped = 0
    for number, raw in _iter_lines(path):
        if not raw.strip():
            continue
        records += 1
        if segments is None:
            text = _canonical(raw)
            units.append({"line": number, "unit": 0, "raw": raw.strip(),
                          "text": text,
                          "fingerprint": simhash(text, tokenize_mode)})
            continue
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            skipped += 1
            continue
        texts = extract_texts(record, segments)
        if not texts:
            skipped += 1
            continue
        for idx, text in enumerate(texts):
            units.append({"line": number, "unit": idx, "raw": text,
                          "text": text,
                          "fingerprint": simhash(text, tokenize_mode)})
    return units, records, skipped


def _char_ngrams(text: str, n: int) -> set[str]:
    """Character n-grams of *text* (empty set if shorter than *n*)."""
    if len(text) < n:
        return set()
    return {text[i:i + n] for i in range(len(text) - n + 1)}


def check_contamination(path: str, benchmark_paths: list[str],
                        threshold: float = 0.9,
                        tokenize_mode: str = "auto",
                        train_field: str | None = None,
                        eval_field: str | None = None,
                        min_fragment: int = 24,
                        ngram_size: int = 8,
                        fragment_threshold: float = 0.8) -> dict[str, Any]:
    """Compare a dataset against benchmark (evaluation) files.

    Evidence is reported in four separate layers, strongest first:

    - ``exact`` — the compared text is identical, byte for byte
      (with a field path: the extracted string; without: the raw
      line, trailing whitespace ignored);
    - ``normalized`` — the text is identical after normalisation
      (case-folding, punctuation removal, whitespace collapsing;
      without a field path: after JSON canonicalisation, so key
      order and spacing differences land here);
    - ``fragment`` — character n-gram coverage: at least
      *fragment_threshold* of the benchmark text's character
      *ngram_size*-grams occur in the dataset text.  This is the
      layer that catches a short benchmark item embedded whole
      inside a much longer training sample, where whole-text
      similarity is diluted.  Benchmark texts shorter than
      *min_fragment* characters are not judged by this layer;
    - ``near`` — SimHash similarity at or above *threshold*.  Near
      matches are warnings only (the caller decides whether
      ``--strict`` promotes them to failures); the three layers
      above are hard evidence and fail the gate.

    Field handling: *train_field* / *eval_field* are field paths
    (see :func:`parse_field_path`; e.g. ``messages[*].content``).
    Records whose path yields no string are skipped and counted —
    never silently treated as clean.  If a named field yields no
    usable value at all on either side, the scan is incomplete:
    a misspelled field name must never look like a clean scan.

    Completeness: if a file cannot be read to the end, or a
    candidate set exceeds :data:`MAX_CANDIDATE_PAIRS`, the result is
    marked ``complete: False`` with an ``incomplete_reason`` and the
    verdict ``INCOMPLETE`` — an unfinished scan never reports a
    passing verdict.
    """
    train_segments = (parse_field_path(train_field)
                      if train_field is not None else None)
    eval_segments = (parse_field_path(eval_field)
                     if eval_field is not None else None)

    incomplete_reason: str | None = None
    try:
        train_units, dataset_records, dataset_skipped = _load_units(
            path, train_segments, tokenize_mode)
    except OSError as exc:
        train_units, dataset_records, dataset_skipped = [], 0, 0
        incomplete_reason = f"dataset file could not be read fully: {exc}"
    bench_units: list[dict[str, Any]] = []
    benchmark_records = benchmark_skipped = 0
    for bench_path in benchmark_paths:
        try:
            units, records, skipped = _load_units(
                bench_path, eval_segments, tokenize_mode)
        except OSError as exc:
            incomplete_reason = (
                f"benchmark file {bench_path} could not be read "
                f"fully: {exc}")
            break
        for unit in units:
            unit["benchmark_file"] = bench_path
        bench_units.extend(units)
        benchmark_records += records
        benchmark_skipped += skipped

    if incomplete_reason is None and train_field is not None \
            and not train_units:
        # A named field that yields no usable value on any line is
        # almost always a misspelled field name.  Comparing nothing
        # against nothing and passing would be a false "clean" —
        # mark the scan incomplete instead.
        incomplete_reason = (
            f"no usable values extracted from dataset field "
            f"'{train_field}' — check the field name")
    if incomplete_reason is None and eval_field is not None \
            and not bench_units:
        incomplete_reason = (
            f"no usable values extracted from benchmark field "
            f"'{eval_field}' — check the field name")

    complete = incomplete_reason is None

    def evidence(unit: dict[str, Any], bench: dict[str, Any],
                 layer: str, score: float) -> dict[str, Any]:
        return {
            "dataset_line": unit["line"],
            "dataset_unit": unit["unit"],
            "benchmark_file": bench["benchmark_file"],
            "benchmark_line": bench["line"],
            "benchmark_unit": bench["unit"],
            "layer": layer,
            "score": round(score, 4),
        }

    exact_matches: list[dict[str, Any]] = []
    normalized_matches: list[dict[str, Any]] = []
    near_matches: list[dict[str, Any]] = []
    fragment_matches: list[dict[str, Any]] = []
    hard_pairs: set[tuple[int, int]] = set()  # unit-index pairs with hard evidence

    if complete:
        bench_raw: dict[str, list[int]] = {}
        bench_norm: dict[str, list[int]] = {}
        for j, bench in enumerate(bench_units):
            bench_raw.setdefault(bench["raw"], []).append(j)
            bench_norm.setdefault(normalize_text(bench["text"]), []).append(j)
        for i, unit in enumerate(train_units):
            for j in bench_raw.get(unit["raw"], []):
                exact_matches.append(evidence(unit, bench_units[j],
                                              "exact", 1.0))
                hard_pairs.add((i, j))
            for j in bench_norm.get(normalize_text(unit["text"]), []):
                if (i, j) not in hard_pairs:
                    normalized_matches.append(
                        evidence(unit, bench_units[j], "normalized", 1.0))
                    hard_pairs.add((i, j))

        # Near layer: banding candidates across the two unit lists.
        train_fps = [u["fingerprint"] for u in train_units]
        bench_fps = [u["fingerprint"] for u in bench_units]
        candidates = cross_candidates(train_fps, bench_fps, threshold)
        if len(candidates) > MAX_CANDIDATE_PAIRS:
            complete = False
            incomplete_reason = (
                f"near-duplicate candidate pairs exceeded the cap of "
                f"{MAX_CANDIDATE_PAIRS}")
            near_matches = []
        else:
            for i, j in sorted(candidates):
                if (i, j) in hard_pairs:
                    continue
                sim = similarity(train_fps[i], bench_fps[j])
                if sim >= threshold:
                    near_matches.append(evidence(
                        train_units[i], bench_units[j], "near", sim))

        # Fragment layer: inverted index over benchmark character
        # n-grams of the normalised texts.
        if complete:
            gram_index: dict[str, list[int]] = {}
            bench_grams: list[set[str]] = []
            for j, bench in enumerate(bench_units):
                grams = _char_ngrams(normalize_text(bench["text"]),
                                     ngram_size)
                bench_grams.append(grams)
                for gram in grams:
                    gram_index.setdefault(gram, []).append(j)
            shared: dict[tuple[int, int], int] = {}
            overflow = False
            for i, unit in enumerate(train_units):
                train_grams = _char_ngrams(normalize_text(unit["text"]),
                                           ngram_size)
                # train_grams is a set, so each (i, j) counter ends
                # up as |train_grams ∩ bench_grams_j| exactly.
                for gram in train_grams:
                    for j in gram_index.get(gram, ()):
                        shared[(i, j)] = shared.get((i, j), 0) + 1
                if len(shared) > MAX_CANDIDATE_PAIRS:
                    overflow = True
                    break
            if overflow:
                complete = False
                incomplete_reason = (
                    f"fragment candidate pairs exceeded the cap of "
                    f"{MAX_CANDIDATE_PAIRS}")
                fragment_matches = []
            else:
                # ``shared[(i, j)]`` is exactly |train_grams ∩
                # bench_grams_j|: each distinct train gram contributed
                # one hit to every bench unit containing it.
                for (i, j), hits in sorted(shared.items()):
                    if (i, j) in hard_pairs:
                        continue
                    bench = bench_units[j]
                    if len(normalize_text(bench["text"])) < min_fragment:
                        continue
                    grams = bench_grams[j]
                    if not grams:
                        continue
                    coverage = hits / len(grams)
                    if coverage >= fragment_threshold:
                        fragment_matches.append(evidence(
                            train_units[i], bench, "fragment", coverage))

    for matches in (exact_matches, normalized_matches, near_matches,
                    fragment_matches):
        matches.sort(key=lambda m: (m["dataset_line"], m["benchmark_file"],
                                    m["benchmark_line"]))
    hard_lines = {m["dataset_line"] for m in
                  exact_matches + normalized_matches + fragment_matches}
    near_lines = {m["dataset_line"] for m in near_matches} - hard_lines
    if not complete:
        verdict = "INCOMPLETE"
    elif hard_lines:
        verdict = "FAIL"
    elif near_lines:
        verdict = "WARN"
    else:
        verdict = "PASS"
    return {
        "file": path,
        "benchmarks": list(benchmark_paths),
        "train_field": train_field,
        "eval_field": eval_field,
        "dataset_records": dataset_records,
        "benchmark_records": benchmark_records,
        "dataset_skipped": dataset_skipped,
        "benchmark_skipped": benchmark_skipped,
        "exact_matches": exact_matches,
        "normalized_matches": normalized_matches,
        "near_matches": near_matches,
        "fragment_matches": fragment_matches,
        "contaminated_lines": len(hard_lines),
        "warning_lines": len(near_lines),
        "complete": complete,
        "incomplete_reason": incomplete_reason,
        "verdict": verdict,
        "ok": verdict in ("PASS", "WARN"),
    }


def file_sha256(path: str) -> str:
    """SHA-256 hex digest of *path*, read in chunks (streaming)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: Version of the manifest structure itself, independent of the tool
#: version, so consumers can pin their parser.
MANIFEST_VERSION = 1


def build_manifest(report: dict[str, Any],
                   spec_path: str | None = None,
                   spec_sha256: str | None = None,
                   policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the reproducible manifest for a :func:`full_report`.

    The file fingerprint (``report["sha256"]`` / ``report["bytes"]``)
    was accumulated by the scan itself over the bytes it actually
    read — the file is never re-opened here.  Alongside the tool
    version and manifest version, the manifest pins the schema spec
    fingerprint and a fingerprint of the *effective policy* (the
    thresholds, tokenisation mode and strictness actually in force),
    so two runs are comparable field by field: same input bytes and
    same policy fingerprint must produce the same verdicts.
    """
    from datetime import datetime, timezone

    from . import __version__

    policy = dict(policy or {})
    policy_fingerprint = hashlib.sha256(
        json.dumps(policy, sort_keys=True).encode("utf-8")
    ).hexdigest()
    spec_info = None
    if spec_path is not None:
        spec_info = {"path": spec_path, "sha256": spec_sha256}
    return {
        "manifest_version": MANIFEST_VERSION,
        "tool": "jsonl-doctor",
        "tool_version": __version__,
        "generated_at": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "file": {
            "path": report["file"],
            "sha256": report["sha256"],
            "bytes": report["bytes"],
        },
        "spec": spec_info,
        "policy": policy,
        "policy_sha256": policy_fingerprint,
        "counts": {
            "total_lines": report["check"]["total_lines"],
            "valid_lines": report["check"]["valid_lines"],
            "bad_lines": report["check"]["bad_lines"],
            "records": report["dupes"]["records"],
            "schema_violations": report["schema"]["violation_count"],
        },
        "sections": report["sections"],
        "verdict": report["verdict"],
        "complete": report["complete"],
    }


def file_stats(path: str) -> dict[str, Any]:
    """Collect structural statistics for *path*."""
    total = blank = parsed = bad = 0
    field_counts: dict[str, int] = {}
    lengths: list[int] = []
    for number, raw in _iter_lines(path):
        total += 1
        if not raw.strip():
            blank += 1
            continue
        lengths.append(len(raw))
        try:
            record = json.loads(raw)
            parsed += 1
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(record, dict):
            for key in record:
                field_counts[key] = field_counts.get(key, 0) + 1
    if lengths:
        length_stats = {
            "min": min(lengths),
            "max": max(lengths),
            "avg": round(sum(lengths) / len(lengths), 2),
        }
    else:
        length_stats = {"min": 0, "max": 0, "avg": 0.0}
    return {
        "file": path,
        "bytes": os.path.getsize(path),
        "total_lines": total,
        "blank_lines": blank,
        "parsed_lines": parsed,
        "bad_lines": bad,
        "field_counts": dict(sorted(field_counts.items())),
        "line_length_chars": length_stats,
        "complete": True,
        "ok": bad == 0,
    }
