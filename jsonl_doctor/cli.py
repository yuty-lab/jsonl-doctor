"""Command-line interface for jsonl-doctor.

Subcommands: ``check``, ``schema`` (validate or ``--infer``), ``dupes``,
``stats``, the one-pass ``report``, ``contaminate`` (dataset vs.
benchmark overlap) and ``secrets`` (PII / credential pattern scan).
Every subcommand accepts ``--json`` for machine-readable output and
returns a non-zero exit code when it finds problems, so the tool can
gate CI pipelines.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__
from .core import (
    build_manifest,
    check_contamination,
    check_file,
    check_schema,
    file_stats,
    find_dupes,
    full_report,
    infer_schema,
    load_schema,
    load_schema_fingerprint,
)
from .secrets import scan_secrets


def _emit(result: dict[str, Any], as_json: bool, render_text) -> int:
    """Print *result* (JSON or via *render_text*) and map it to an exit code.

    Unified exit codes: 0 = complete scan, passed; 1 = gate failed;
    2 = the scan did not complete (never report an unfinished scan
    as passed).
    """
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        render_text(result)
    if result.get("complete") is False:
        return 2
    return 0 if result["ok"] else 1


def _render_check(r: dict[str, Any]) -> None:
    print(f"File: {r['file']}")
    print(f"Total lines: {r['total_lines']}  Blank: {r['blank_lines']}  "
          f"Valid: {r['valid_lines']}  Bad: {r['bad_lines']}")
    for err in r["errors"]:
        print(f"  line {err['line']}: {err['error']}")
    print("Result: OK" if r["ok"] else "Result: FAIL")


def _render_schema(r: dict[str, Any]) -> None:
    print(f"File: {r['file']}")
    print(f"Records checked: {r['records_checked']}  "
          f"Skipped (non-object): {r['records_skipped']}")
    print(f"Violations: {r['violation_count']}")
    for v in r["violations"]:
        where = f"line {v['line']}"
        if v["field"]:
            where += f", field '{v['field']}'"
        print(f"  {where}: {v['problem']}")
    print("Result: OK" if r["ok"] else "Result: FAIL")


def _render_dupes(r: dict[str, Any]) -> None:
    print(f"File: {r['file']}")
    if r["field"] is not None:
        print(f"Field: {r['field']} (fingerprinting this field's text only)")
    print(f"Records scanned: {r['records']}")
    if r["skipped_lines"]:
        print(f"Skipped lines: {r['skipped_lines']} "
              "(field missing or not a string)")
    print(f"Exact duplicate groups: {len(r['exact_duplicates'])}")
    for group in r["exact_duplicates"]:
        lines = ", ".join(str(n) for n in group["lines"])
        print(f"  lines {lines} ({group['count']} copies)")
    print(f"Near-duplicate pairs: {len(r['near_duplicates'])}")
    for pair in r["near_duplicates"]:
        a, b = pair["lines"]
        print(f"  lines {a} & {b}: similarity {pair['similarity']:.2f}")
    if not r["complete"]:
        print(f"Result: INCOMPLETE ({r['incomplete_reason']})")
    else:
        print("Result: OK" if r["ok"] else "Result: FAIL")


def _render_contaminate(r: dict[str, Any]) -> None:
    print(f"Dataset: {r['file']} ({r['dataset_records']} records, "
          f"{r['dataset_skipped']} skipped)")
    benches = ", ".join(r["benchmarks"])
    print(f"Benchmarks: {benches} ({r['benchmark_records']} records, "
          f"{r['benchmark_skipped']} skipped)")
    if r["train_field"] or r["eval_field"]:
        print(f"Fields: train={r['train_field'] or '(whole record)'}  "
              f"eval={r['eval_field'] or '(whole record)'}")
    layers = [
        ("exact", "Exact matches", r["exact_matches"]),
        ("normalized", "Normalized matches", r["normalized_matches"]),
        ("fragment", "Fragment matches", r["fragment_matches"]),
        ("near", "Near matches (warning only)", r["near_matches"]),
    ]
    for _key, title, matches in layers:
        print(f"{title}: {len(matches)}")
        for m in matches:
            score_name = "coverage" if m["layer"] == "fragment" else "similarity"
            print(f"  dataset line {m['dataset_line']} ~ "
                  f"{m['benchmark_file']} line {m['benchmark_line']}: "
                  f"{score_name} {m['score']:.2f}")
    print(f"Contaminated dataset lines: {r['contaminated_lines']}  "
          f"Warning-only lines: {r['warning_lines']}")
    if not r["complete"]:
        print(f"INCOMPLETE: {r['incomplete_reason']}")
    print(f"Verdict: {r['verdict']}")


def _render_secrets(r: dict[str, Any]) -> None:
    print(f"File: {r['file']}")
    print(f"Lines scanned: {r['lines_scanned']}")
    print(f"Findings: {r['total_findings']}")
    for rule, count in r["counts"].items():
        print(f"  {rule}: {count}")
    for f in r["findings"]:
        where = f"line {f['line']}"
        if f["field"]:
            where += f", field '{f['field']}'"
        print(f"  {where}: {f['rule']}")
    print("Result: OK" if r["ok"] else "Result: FAIL")


def _render_stats(r: dict[str, Any]) -> None:
    print(f"File: {r['file']}")
    print(f"Size: {r['bytes']} bytes")
    print(f"Lines: {r['total_lines']} total, {r['blank_lines']} blank, "
          f"{r['parsed_lines']} parsed, {r['bad_lines']} bad")
    print("Field frequency (top-level keys):")
    for field, count in r["field_counts"].items():
        print(f"  {field}: {count}")
    lengths = r["line_length_chars"]
    print(f"Line length (chars): min {lengths['min']}, "
          f"max {lengths['max']}, avg {lengths['avg']}")
    print("Result: OK" if r["ok"] else "Result: FAIL")


def _render_report(r: dict[str, Any]) -> None:
    check, schema = r["check"], r["schema"]
    dupes, stats = r["dupes"], r["stats"]
    print(f"File: {r['file']}  ({r['bytes']} bytes)")
    print(f"[check]  {check['total_lines']} lines: {check['valid_lines']} valid, "
          f"{check['bad_lines']} bad, {check['blank_lines']} blank")
    for err in check["errors"]:
        print(f"           line {err['line']}: {err['error']}")
    if r["sections"]["schema"] == "SKIPPED":
        print("[schema] skipped (no --spec given)")
    else:
        print(f"[schema] {schema['records_checked']} records checked, "
              f"{schema['violation_count']} violations")
        for v in schema["violations"]:
            where = f"line {v['line']}"
            if v["field"]:
                where += f", field '{v['field']}'"
            print(f"           {where}: {v['problem']}")
    print(f"[dupes]  {dupes['records']} records: "
          f"{len(dupes['exact_duplicates'])} exact groups, "
          f"{len(dupes['near_duplicates'])} near-duplicate pairs")
    for group in dupes["exact_duplicates"]:
        lines = ", ".join(str(n) for n in group["lines"])
        print(f"           exact: lines {lines} ({group['count']} copies)")
    for pair in dupes["near_duplicates"]:
        a, b = pair["lines"]
        print(f"           near: lines {a} & {b}, similarity {pair['similarity']:.2f}")
    lengths = stats["line_length_chars"]
    fields = ", ".join(f"{k} x{v}" for k, v in stats["field_counts"].items())
    print(f"[stats]  fields: {fields}")
    print(f"           line length (chars): min {lengths['min']}, "
          f"max {lengths['max']}, avg {lengths['avg']}")
    print("Verdict:")
    for name, status in r["sections"].items():
        print(f"  {name:<7} {status}")
    print(f"  {'OVERALL':<7} {r['verdict']}")


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser (kept separate for testability).

    Extension point: adding a subcommand means adding one ``add_parser``
    block here plus one dispatch branch in :func:`main`.  Analysis
    routines live in :mod:`jsonl_doctor.core` and return plain dicts,
    so new checks never need to touch the renderers.
    """
    parser = argparse.ArgumentParser(
        prog="jsonl-doctor",
        description="Check the health of JSON Lines datasets used for LLM "
                    "training and evaluation: JSON validity, schema "
                    "conformance, duplicates and structural statistics.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser(
        "check", help="validate that every line parses as JSON"
    )
    p_check.add_argument("file", help="path to the .jsonl file")
    p_check.add_argument("--json", action="store_true", help="emit JSON report")

    p_schema = sub.add_parser(
        "schema",
        help="validate records against a schema spec file, or infer one "
             "from the data with --infer",
    )
    p_schema.add_argument("file", help="path to the .jsonl file")
    p_schema.add_argument("--spec", help="path to the schema spec JSON file")
    p_schema.add_argument(
        "--infer",
        action="store_true",
        help="infer a spec (fields, types, occurrence rates) from the data "
             "instead of validating",
    )
    p_schema.add_argument(
        "--out",
        help="with --infer: write the inferred spec to this file "
             "instead of stdout",
    )
    p_schema.add_argument("--json", action="store_true", help="emit JSON report")

    p_dupes = sub.add_parser(
        "dupes", help="find exact and near (SimHash) duplicates"
    )
    p_dupes.add_argument("file", help="path to the .jsonl file")
    p_dupes.add_argument(
        "--field",
        help="fingerprint only this field's string value instead of the "
             "whole record (lines missing the field are skipped)",
    )
    p_dupes.add_argument(
        "--threshold",
        type=float,
        default=0.9,
        help="minimum SimHash similarity for near-duplicates (default: 0.9)",
    )
    p_dupes.add_argument(
        "--tokenize",
        choices=["auto", "word", "char"],
        default="auto",
        help="SimHash tokenisation: word tokens, character bigrams, or "
             "auto (character bigrams for CJK-heavy text; default: auto)",
    )
    p_dupes.add_argument("--json", action="store_true", help="emit JSON report")

    p_contaminate = sub.add_parser(
        "contaminate",
        help="check a dataset against benchmark files for contamination "
             "(exact copies and lightly rewritten near-copies)",
    )
    p_contaminate.add_argument("file", help="path to the dataset .jsonl file")
    p_contaminate.add_argument(
        "--benchmark",
        action="append",
        required=True,
        metavar="FILE",
        help="benchmark / evaluation .jsonl file to compare against "
             "(repeatable)",
    )
    p_contaminate.add_argument(
        "--train-field",
        help="field path in the dataset records to compare "
             "(e.g. 'question' or 'messages[*].content'); default: "
             "the whole record",
    )
    p_contaminate.add_argument(
        "--eval-field",
        help="field path in the benchmark records to compare; "
             "default: the whole record",
    )
    p_contaminate.add_argument(
        "--threshold",
        type=float,
        default=0.9,
        help="minimum SimHash similarity for near matches, which are "
             "warnings only unless --strict (default: 0.9)",
    )
    p_contaminate.add_argument(
        "--strict",
        action="store_true",
        help="treat near matches as gate failures too",
    )
    p_contaminate.add_argument(
        "--min-fragment",
        type=int,
        default=24,
        help="benchmark texts shorter than this many characters are "
             "not judged by the fragment layer (default: 24)",
    )
    p_contaminate.add_argument(
        "--ngram",
        type=int,
        default=8,
        help="character n-gram size for the fragment layer (default: 8)",
    )
    p_contaminate.add_argument(
        "--fragment-threshold",
        type=float,
        default=0.8,
        help="minimum benchmark n-gram coverage for a fragment "
             "match (default: 0.8)",
    )
    p_contaminate.add_argument(
        "--tokenize",
        choices=["auto", "word", "char"],
        default="auto",
        help="SimHash tokenisation (default: auto)",
    )
    p_contaminate.add_argument(
        "--json", action="store_true", help="emit JSON report"
    )

    p_secrets = sub.add_parser(
        "secrets",
        help="scan for high-confidence credential shapes (private-key "
             "headers, AWS/GitHub/OpenAI keys, api_key assignments); "
             "matched values are never printed",
    )
    p_secrets.add_argument("file", help="path to the .jsonl file")
    p_secrets.add_argument("--json", action="store_true", help="emit JSON report")

    p_stats = sub.add_parser(
        "stats", help="report size, field frequency and line-length stats"
    )
    p_stats.add_argument("file", help="path to the .jsonl file")
    p_stats.add_argument("--json", action="store_true", help="emit JSON report")

    p_report = sub.add_parser(
        "report",
        help="one-pass intake physical: check + schema + dupes + stats "
             "with a PASS/WARN/FAIL verdict",
    )
    p_report.add_argument("file", help="path to the .jsonl file")
    p_report.add_argument(
        "--spec", help="optional schema spec file to validate against"
    )
    p_report.add_argument(
        "--threshold",
        type=float,
        default=0.9,
        help="minimum SimHash similarity for near-duplicates (default: 0.9)",
    )
    p_report.add_argument(
        "--strict",
        action="store_true",
        help="exit non-zero on a WARN verdict as well as FAIL",
    )
    p_report.add_argument(
        "--tokenize",
        choices=["auto", "word", "char"],
        default="auto",
        help="SimHash tokenisation (default: auto)",
    )
    p_report.add_argument(
        "--manifest",
        metavar="FILE",
        help="also write a machine-readable manifest (file SHA-256, tool "
             "version, timestamp, verdicts, spec fingerprint) to FILE",
    )
    p_report.add_argument("--json", action="store_true", help="emit JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "check":
            return _emit(check_file(args.file), args.json, _render_check)
        if args.command == "schema":
            if args.infer:
                inferred = infer_schema(args.file)
                payload = json.dumps(inferred, indent=2, ensure_ascii=False)
                if args.out:
                    with open(args.out, "w", encoding="utf-8") as handle:
                        handle.write(payload + "\n")
                    print(f"Inferred spec written to {args.out} "
                          f"({inferred['records_seen']} records, "
                          f"{len(inferred['types'])} fields)")
                else:
                    print(payload)
                return 0
            if not args.spec:
                print("error: schema needs --spec FILE or --infer",
                      file=sys.stderr)
                return 2
            spec = load_schema(args.spec)
            result = check_schema(args.file, spec)
            return _emit(result, args.json, _render_schema)
        if args.command == "dupes":
            result = find_dupes(args.file, threshold=args.threshold,
                                field=args.field,
                                tokenize_mode=args.tokenize)
            return _emit(result, args.json, _render_dupes)
        if args.command == "contaminate":
            result = check_contamination(
                args.file, args.benchmark, threshold=args.threshold,
                tokenize_mode=args.tokenize,
                train_field=args.train_field, eval_field=args.eval_field,
                min_fragment=args.min_fragment, ngram_size=args.ngram,
                fragment_threshold=args.fragment_threshold)
            if args.json:
                print(json.dumps(result, indent=2, ensure_ascii=False))
            else:
                _render_contaminate(result)
            if not result["complete"]:
                return 2
            if result["verdict"] == "FAIL":
                return 1
            if result["verdict"] == "WARN" and args.strict:
                return 1
            return 0
        if args.command == "secrets":
            return _emit(scan_secrets(args.file), args.json, _render_secrets)
        if args.command == "stats":
            return _emit(file_stats(args.file), args.json, _render_stats)
        if args.command == "report":
            spec = None
            spec_sha256 = None
            if args.spec:
                spec, spec_sha256 = load_schema_fingerprint(args.spec)
            result = full_report(args.file, spec=spec,
                                 threshold=args.threshold,
                                 tokenize_mode=args.tokenize)
            if args.json:
                print(json.dumps(result, indent=2, ensure_ascii=False))
            else:
                _render_report(result)
            if args.manifest:
                policy = {
                    "command": "report",
                    "threshold": args.threshold,
                    "tokenize": args.tokenize,
                    "strict": args.strict,
                    "spec_sha256": spec_sha256,
                }
                manifest = build_manifest(result, spec_path=args.spec,
                                          spec_sha256=spec_sha256,
                                          policy=policy)
                with open(args.manifest, "w", encoding="utf-8") as handle:
                    handle.write(json.dumps(manifest, indent=2,
                                            ensure_ascii=False) + "\n")
                print(f"Manifest written to {args.manifest}")
            if not result["complete"]:
                return 2
            if result["verdict"] == "FAIL":
                return 1
            if result["verdict"] == "WARN" and args.strict:
                return 1
            return 0
    except FileNotFoundError as exc:
        print(f"error: no such file: {exc.filename}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2  # pragma: no cover - argparse enforces a valid subcommand


if __name__ == "__main__":
    sys.exit(main())
