# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-06

### Added

- `contaminate` command: dataset-vs-benchmark comparison in four
  evidence layers — raw exact, normalised exact (case-folding,
  punctuation removal, whitespace collapsing), fragment (character
  n-gram coverage, catches benchmark items embedded whole inside
  longer training samples) and SimHash near (warning only unless
  `--strict`). Per-side field paths (`--train-field` / `--eval-field`)
  support dot paths and `[*]` wildcards such as
  `messages[*].content`; skipped records are counted on both sides.
  Incomplete scans (unreadable input, candidate-cap overflow) report
  verdict `INCOMPLETE` and exit 2 instead of passing.
- `secrets` command: high-confidence credential shapes only —
  private-key headers, AWS access key IDs, GitHub tokens, OpenAI-style
  keys and generic `api_key = ...` assignments. Reports rule name,
  line number, top-level field and counts; matched values are never
  printed, not even masked. General PII (emails, phone numbers,
  IBANs, card numbers) is deliberately out of scope.
- `report --manifest FILE`: machine-readable receipt whose file
  SHA-256 is accumulated during the scan over the bytes actually
  read, plus byte count, spec-file SHA-256, a SHA-256 fingerprint of
  the effective policy, tool and manifest versions, per-section
  verdicts and a `complete` flag.
- `dupes --field`: fingerprint one field's text (field paths
  supported); lines yielding no string are skipped and counted.
- `dupes` / `contaminate` / `report --tokenize auto|word|char`:
  automatic tokenisation switches to character bigrams for CJK-heavy
  text, so Chinese/Japanese records compare meaningfully.
- Banded (LSH-style) candidate generation for near-duplicate search:
  the fingerprint is split into at least k+1 bands, guaranteeing the
  same results as a brute-force pairwise scan (asserted by tests);
  candidate sets are capped, with overflow marking the scan
  incomplete.
- `python -m jsonl_doctor` entry point (`jsonl_doctor/__main__.py`).
- Input robustness: BOM tolerated (UTF-8-SIG decoding), CRLF files
  handled like LF files, byte-level reading throughout.
- Adversarial test fixtures (empty file, array/scalar lines, >100k
  character line, CJK + emoji, duplicate keys, BOM, CRLF) and
  contamination acceptance fixtures (verbatim copy, light edit, deep
  rewrite, same-template negative control, embedded copy).
- READMEs in Simplified Chinese, Japanese and Spanish alongside the
  English master, with language switcher links in all four.

### Changed

- Exit codes unified across all commands: 0 = scan completed and
  passed, 1 = gate failed, 2 = usage / configuration / I/O error or
  incomplete scan.
- `report` now computes the file SHA-256 and byte count during its
  single scan instead of stat-ing the file afterwards.
- Test suite grown from 25 to 61 tests, including a brute-force
  equivalence check for banding and a cross-process
  (`PYTHONHASHSEED`) output-stability check; all feature hashing uses
  MD5/SHA-256, never Python's salted built-in `hash()`.

### Fixed

- False green on a misspelled field name: `contaminate` with
  `--train-field` / `--eval-field`, and `dupes --field`, used to
  report PASS / OK with exit code 0 when the named field extracted
  zero usable values (every record skipped). Both now report
  `INCOMPLETE` with the reason ("no usable values extracted from
  ... field ... — check the field name") and exit code 2.
  Regression tests added (suite now 67 tests).

## [0.1.0] - 2026-12-06

### Added

- `check` command: per-line JSON validation with line numbers and parser
  error messages, plus total / blank / valid / bad line counts.
- `schema` command: validation against a JSON spec file (required fields
  and per-field types), reporting every violation with its line number.
- `schema --infer`: automatic spec inference from the data itself —
  field names, resolved types, required fields and per-field occurrence
  rates — emitted as a spec file that can be fed straight back into
  `schema` validation.
- `dupes` command: exact duplicate detection (key-order insensitive)
  and near-duplicate detection based on 64-bit SimHash fingerprints
  with a configurable similarity threshold.
- `stats` command: file size, line counts, top-level field frequency
  and line-length distribution (min / max / average).
- `report` command: a one-pass intake check-up that streams the file
  once, runs all four analyses, and ends with per-section and overall
  PASS / WARN / FAIL verdicts; `--strict` makes WARN fail the run too.
- Text and `--json` report formats for every command, and CI-friendly
  exit codes (0 = clean, 1 = problems found, 2 = usage / I/O error).
- Zero third-party dependencies: Python standard library only.
- Unit test suite (25 tests) runnable with `python3 -m unittest`.
