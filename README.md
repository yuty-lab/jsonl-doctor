# jsonl-doctor

**A read-only CI gate for LLM training and eval data.**

[English](README.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)](pyproject.toml)

jsonl-doctor checks JSON Lines datasets before they enter a training
or evaluation pipeline: line-level validity, schema conformance (with
automatic spec inference), exact and near duplicates, benchmark
contamination, and credential-shaped secrets — ending in a single
PASS / WARN / FAIL gate verdict with CI-friendly exit codes.

Three properties define the tool:

- **Zero dependencies.** Python standard library only. There is
  nothing to pip-install and no environment to build: copy the
  directory and run it.
- **Strictly read-only.** The tool never modifies, fixes or rewrites
  your data. It renders verdicts and evidence; what you do with them
  is your pipeline's business.
- **One gate, with a receipt.** Schema inference and a reproducible,
  machine-readable manifest (file hash taken *during* the scan,
  spec fingerprint, effective-policy fingerprint) fold into the same
  gate, so a passing run can be re-verified later, byte for byte.

## Red → green in thirty seconds

A training file that accidentally contains evaluation items:

```console
$ ./jsonl-doctor contaminate examples/train.jsonl --benchmark examples/eval.jsonl --train-field question --eval-field question
Dataset: examples/train.jsonl (3 records, 0 skipped)
Benchmarks: examples/eval.jsonl (3 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 1
  dataset line 1 ~ examples/eval.jsonl line 1: similarity 1.00
Normalized matches: 0
Fragment matches: 1
  dataset line 2 ~ examples/eval.jsonl line 2: coverage 0.91
Near matches (warning only): 0
Contaminated dataset lines: 2  Warning-only lines: 0
Verdict: FAIL
```

Remove the contaminated records and the same command goes green:

```console
$ ./jsonl-doctor contaminate examples/train-clean.jsonl --benchmark examples/eval.jsonl --train-field question --eval-field question
Dataset: examples/train-clean.jsonl (2 records, 0 skipped)
Benchmarks: examples/eval.jsonl (3 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 0
Normalized matches: 0
Fragment matches: 0
Near matches (warning only): 0
Contaminated dataset lines: 0  Warning-only lines: 0
Verdict: PASS
```

## Table of contents

- [The problem](#the-problem)
- [Features](#features)
- [Install](#install)
- [Usage](#usage)
  - [check — is every line valid JSON?](#check--is-every-line-valid-json)
  - [schema — do records match the spec?](#schema--do-records-match-the-spec)
  - [schema --infer — generate the spec from the data](#schema---infer--generate-the-spec-from-the-data)
  - [dupes — exact and near duplicates](#dupes--exact-and-near-duplicates)
  - [contaminate — is the benchmark inside your training data?](#contaminate--is-the-benchmark-inside-your-training-data)
  - [secrets — credential shapes](#secrets--credential-shapes)
  - [stats — structural overview](#stats--structural-overview)
  - [report — the one-pass gate, with a manifest](#report--the-one-pass-gate-with-a-manifest)
- [How it compares](#how-it-compares)
- [Memory profile](#memory-profile)
- [How it works](#how-it-works)
- [Exit codes](#exit-codes)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

## The problem

JSON Lines (`.jsonl`) is the de-facto format for LLM fine-tuning sets,
evaluation benchmarks and prompt/response logs. It is also fragile in
ways that stay invisible until they hurt:

- A truncated line or a missing brace makes a loader crash — or, worse,
  silently drop records.
- Fields drift over time: a producer starts emitting `id` as a string,
  or a required field quietly disappears from some records.
- Duplicated and near-duplicated examples leak between train and test
  splits and inflate evaluation scores.
- Benchmark items end up inside training data — sometimes copied
  verbatim, sometimes lightly rewritten, sometimes embedded whole
  inside longer samples.
- Credentials get committed into datasets and stay there.

Generic JSON tools validate *syntax*. jsonl-doctor validates the
*dataset*, and it does so without ever touching the data.

## Features

| Command | What it does |
| --- | --- |
| `check` | Parses every line as JSON; reports bad lines with line numbers and parser error messages, plus total / blank / valid / bad counts. |
| `schema` | Validates records against a small JSON spec (required fields + per-field types); reports every violation with its line number. |
| `schema --infer` | **Generates** a spec from the data itself: field names, resolved types, required fields, and per-field occurrence rates. Feed it back into `schema` to lock the spec in. |
| `dupes` | Finds exact duplicates (key-order insensitive) and near-duplicates via 64-bit SimHash fingerprints with banded candidate generation. `--field` fingerprints one field's text (paths like `messages[*].content` work); `--tokenize` selects word / character-bigram / auto tokenisation. |
| `contaminate` | Compares a dataset against benchmark files in four evidence layers — raw exact, normalised exact, fragment (character n-gram coverage), and SimHash near — with per-side field paths, per-pair line-number evidence, and hard failure on the first three layers. |
| `secrets` | Scans for high-confidence credential shapes only (private-key headers, AWS access key IDs, GitHub tokens, OpenAI-style keys, `api_key = ...` assignments). Reports rule, line and field — never the value. |
| `stats` | Reports file size, line counts, top-level field frequency, and line-length distribution (min / max / average). |
| `report` | Runs check + schema + dupes + stats in **one streaming pass** and ends with per-section and overall PASS / WARN / FAIL verdicts. `--manifest` additionally writes a reproducible JSON receipt. |

Every command supports `--json` machine-readable output and uses the
unified exit codes described in [Exit codes](#exit-codes).

## Install

No third-party dependencies — Python 3.9+ standard library only.

```bash
# Option 1: run straight from a clone
git clone https://github.com/jsonl-doctor/jsonl-doctor.git
cd jsonl-doctor
./jsonl-doctor --help

# Option 2: module entry point, same thing
python3 -m jsonl_doctor --help

# Option 3: install the console script
pip install .
jsonl-doctor --help
```

## Usage

The examples below run against the files in `examples/` and
`tests/fixtures/`. All output shown is real program output.

### check — is every line valid JSON?

```console
$ ./jsonl-doctor check examples/sample.jsonl
File: examples/sample.jsonl
Total lines: 11  Blank: 1  Valid: 8  Bad: 2
  line 6: Expecting ',' delimiter: line 1 column 78 (char 77)
  line 7: Unterminated string starting at: line 1 column 19 (char 18)
Result: FAIL
```

### schema — do records match the spec?

A spec is a small JSON file (`examples/schema.json`):

```json
{"required": ["id", "text", "label"],
 "types": {"id": "int", "text": "str", "label": "str"}}
```

```console
$ ./jsonl-doctor schema examples/sample.jsonl --spec examples/schema.json
File: examples/sample.jsonl
Records checked: 8  Skipped (non-object): 0
Violations: 4
  line 6: invalid JSON: Expecting ',' delimiter: line 1 column 78 (char 77)
  line 7: invalid JSON: Unterminated string starting at: line 1 column 19 (char 18)
  line 8, field 'text': missing required field
  line 9, field 'id': expected int, got str
Result: FAIL
```

Supported type names: `str`, `int`, `float`, `number`, `bool`, `list`,
`dict`, `null`, `any`. (JSON booleans are never accepted as `int`.)

### schema --infer — generate the spec from the data

Don't have a spec yet? Infer one. The output is a ready-to-use spec
plus per-field statistics:

```console
$ ./jsonl-doctor schema examples/sample.jsonl --infer
{
  "required": [
    "id",
    "label"
  ],
  "types": {
    "id": "any",
    "text": "str",
    "label": "str"
  },
  "field_stats": {
    "id": {
      "type": "any",
      "present_in": 8,
      "occurrence_rate": 1.0
    },
    "text": {
      "type": "str",
      "present_in": 7,
      "occurrence_rate": 0.875
    },
    "label": {
      "type": "str",
      "present_in": 8,
      "occurrence_rate": 1.0
    }
  },
  "records_seen": 8
}
```

Note how inference honestly surfaces the data's own problems: `id`
resolves to `any` because one record carries a string id, and `text`
has an occurrence rate of 0.875 because one record is missing it.
Save the inferred spec with `--out spec.json`, review it, then use it
with `schema --spec spec.json` to hold future data to that standard.

### dupes — exact and near duplicates

```console
$ ./jsonl-doctor dupes examples/sample.jsonl
File: examples/sample.jsonl
Records scanned: 10
Exact duplicate groups: 1
  lines 2, 5 (2 copies)
Near-duplicate pairs: 3
  lines 1 & 4: similarity 0.95
  lines 2 & 11: similarity 0.91
  lines 5 & 11: similarity 0.91
Result: FAIL
```

Exact duplicates are compared on canonicalised JSON, so key order does
not hide them. Near-duplicates use SimHash (see
[How it works](#how-it-works)); tune the sensitivity with `--threshold`
(default `0.9`).

Fingerprint a single field instead of the whole record — two records
that differ only in an `id` are then recognised as duplicates of the
text they carry:

```console
$ ./jsonl-doctor dupes examples/sample.jsonl --field text
File: examples/sample.jsonl
Field: text (fingerprinting this field's text only)
Records scanned: 7
Skipped lines: 3 (field missing or not a string)
Exact duplicate groups: 2
  lines 1, 4 (2 copies)
  lines 2, 5 (2 copies)
Near-duplicate pairs: 0
Result: FAIL
```

`--field` accepts field paths, so `messages[*].content` fingerprints
every message's content. Lines where the path yields no string are
skipped and counted, never silently treated as checked.

Tokenisation is automatic: text whose characters are mostly CJK is
fingerprinted with character bigrams instead of word tokens, so
Chinese or Japanese records compare meaningfully:

```console
$ ./jsonl-doctor dupes tests/fixtures/cjk-emoji.jsonl --threshold 0.8
File: tests/fixtures/cjk-emoji.jsonl
Records scanned: 3
Exact duplicate groups: 0
Near-duplicate pairs: 1
  lines 1 & 2: similarity 0.86
Result: FAIL
```

Override with `--tokenize word|char|auto` when you need to pin the
behaviour.

### contaminate — is the benchmark inside your training data?

`contaminate` compares a dataset against one or more benchmark files
and reports evidence in four separate layers:

1. **Exact** — the compared text is byte-identical (with field paths:
   the extracted string; without: the raw line).
2. **Normalized** — identical after normalisation: Unicode
   case-folding, punctuation removal, whitespace collapsing (without
   field paths: after JSON canonicalisation, so key-order and spacing
   differences land in this layer).
3. **Fragment** — character n-gram coverage: at least
   `--fragment-threshold` (default 0.8) of the benchmark text's
   character `--ngram` (default 8) grams occur in the dataset text.
   This layer exists for one job: catching a short benchmark item
   embedded whole inside a much longer training sample, where
   whole-text similarity is diluted below any sane threshold.
   Benchmark texts shorter than `--min-fragment` characters
   (default 24) are not judged by this layer.
4. **Near** — SimHash similarity at or above `--threshold`
   (default 0.9). Near matches are **warnings only**; add `--strict`
   to fail the gate on them too. Layers 1–3 are hard evidence and
   fail the gate on their own.

Both sides accept field paths (`--train-field`, `--eval-field`),
including list wildcards such as `messages[*].content`. Records whose
path yields no string are skipped and counted on both sides.

The acceptance fixtures in `tests/fixtures/` (train file checked
against the eval file, both compared on the `question` field) show
exactly what each layer does and does not catch:

| Case | Lines | Result |
| --- | --- | --- |
| Verbatim copy of a benchmark item | dataset 1 ~ eval 1 | **exact**, similarity 1.00 |
| Light edit (one word changed) | dataset 2 ~ eval 2 | **fragment** coverage 0.93, and **near** similarity 0.92 |
| Benchmark item embedded whole in a long training passage | dataset 5 ~ eval 5 | **fragment** coverage 1.00; the near layer does *not* fire — whole-text similarity is diluted by the surrounding text |
| Deep rewrite (same question, restated as a statement with mostly different words) | dataset 3 vs eval 3 | **not caught** by any layer — a documented limitation, not a silent gap |
| Same instruction template, unrelated content | dataset 4 vs eval 4 | correctly **not flagged** (the shared template is a small fraction of the text, so coverage stays low) |
| Unrelated record | dataset 6 | not flagged |

```console
$ ./jsonl-doctor contaminate tests/fixtures/contam-train.jsonl --benchmark tests/fixtures/contam-eval.jsonl --train-field question --eval-field question
Dataset: tests/fixtures/contam-train.jsonl (6 records, 0 skipped)
Benchmarks: tests/fixtures/contam-eval.jsonl (5 records, 0 skipped)
Fields: train=question  eval=question
Exact matches: 1
  dataset line 1 ~ tests/fixtures/contam-eval.jsonl line 1: similarity 1.00
Normalized matches: 0
Fragment matches: 2
  dataset line 2 ~ tests/fixtures/contam-eval.jsonl line 2: coverage 0.93
  dataset line 5 ~ tests/fixtures/contam-eval.jsonl line 5: coverage 1.00
Near matches (warning only): 1
  dataset line 2 ~ tests/fixtures/contam-eval.jsonl line 2: similarity 0.92
Contaminated dataset lines: 3  Warning-only lines: 0
Verdict: FAIL
```

If any input cannot be read to the end, or a candidate set exceeds
its safety cap, the verdict is `INCOMPLETE` and the exit code is 2 —
an unfinished scan is never reported as "no contamination found".

### secrets — credential shapes

```console
$ ./jsonl-doctor secrets examples/secrets.jsonl
File: examples/secrets.jsonl
Lines scanned: 7
Findings: 5
  aws_access_key: 1
  generic_credential_assignment: 1
  github_token: 1
  openai_key: 1
  private_key_header: 1
  line 2, field 'config': openai_key
  line 3, field 'note': aws_access_key
  line 4, field 'token': github_token
  line 5, field 'key_material': private_key_header
  line 6, field 'db': generic_credential_assignment
Result: FAIL
```

The scope is deliberately narrow — only credential shapes that can
be recognised with high confidence:

- private-key headers (`-----BEGIN ... PRIVATE KEY-----`),
- AWS access key IDs (`AKIA...` / `ASIA...`),
- GitHub tokens (`ghp_...`, `github_pat_...`, …),
- OpenAI-style keys (`sk-...`, `sk-proj-...`),
- generic assignments (`api_key = ...`, `password: ...`, …).

Reports contain the rule name, line number, top-level field and
counts — **never the matched value, not even masked** — so a report
can be pasted into an issue tracker safely. This is a pattern
scanner, not a PII engine: email addresses, phone numbers, IBANs and
card numbers are *not* scanned (see [Roadmap](#roadmap)), and a clean
result means only "none of these credential shapes were found",
never "this file contains nothing sensitive".

### stats — structural overview

```console
$ ./jsonl-doctor stats examples/sample.jsonl
File: examples/sample.jsonl
Size: 1138 bytes
Lines: 11 total, 1 blank, 8 parsed, 2 bad
Field frequency (top-level keys):
  id: 8
  label: 8
  text: 7
Line length (chars): min 32, max 158, avg 112.7
Result: FAIL
```

### report — the one-pass gate, with a manifest

One command, one streaming pass, a verdict at the end:

```console
$ ./jsonl-doctor report examples/sample.jsonl --spec examples/schema.json
File: examples/sample.jsonl  (1138 bytes)
[check]  11 lines: 8 valid, 2 bad, 1 blank
           line 6: Expecting ',' delimiter: line 1 column 78 (char 77)
           line 7: Unterminated string starting at: line 1 column 19 (char 18)
[schema] 8 records checked, 4 violations
           line 6: invalid JSON: Expecting ',' delimiter: line 1 column 78 (char 77)
           line 7: Unterminated string starting at: line 1 column 19 (char 18)
           line 8, field 'text': missing required field
           line 9, field 'id': expected int, got str
[dupes]  10 records: 1 exact groups, 3 near-duplicate pairs
           exact: lines 2, 5 (2 copies)
           near: lines 1 & 4, similarity 0.95
           near: lines 2 & 11, similarity 0.91
           near: lines 5 & 11, similarity 0.91
[stats]  fields: id x8, label x8, text x7
           line length (chars): min 32, max 158, avg 112.7
Verdict:
  check   FAIL
  schema  FAIL
  dupes   FAIL
  stats   PASS
  OVERALL FAIL
```

Verdict rules: malformed lines, schema violations, or exact
duplicates produce **FAIL**; near-duplicates alone produce **WARN**;
otherwise **PASS**. The exit code follows the verdict (FAIL → 1;
add `--strict` to make WARN fail the run as well). `--spec` is
optional — without it, the schema section reports SKIPPED.

Add `--manifest FILE` to also write a machine-readable receipt. The
file hash is accumulated **during** the scan, over the bytes the scan
actually read — the file is not re-opened afterwards:

```json
{
  "manifest_version": 1,
  "tool": "jsonl-doctor",
  "tool_version": "0.2.0",
  "generated_at": "2026-12-06T17:00:54Z",
  "file": {
    "path": "examples/sample.jsonl",
    "sha256": "86844cdbcf669b23e1c48ec0769c8a9c3e90abf6ea2e87515f6a09c0e14e1eb3",
    "bytes": 1138
  },
  "spec": {
    "path": "examples/schema.json",
    "sha256": "6a9535e4edfc8afd85cfd76adbd31a91c6278b1dfa95bd03026b6cdb60efe168"
  },
  "policy": {
    "command": "report",
    "threshold": 0.9,
    "tokenize": "auto",
    "strict": false,
    "spec_sha256": "6a9535e4edfc8afd85cfd76adbd31a91c6278b1dfa95bd03026b6cdb60efe168"
  },
  "policy_sha256": "e052ae0e43b8619f2a9665a58c2d9c07f86fd5326af2be537f8ff8dafa3be06e",
  "counts": {
    "total_lines": 11,
    "valid_lines": 8,
    "bad_lines": 2,
    "records": 10,
    "schema_violations": 4
  },
  "sections": {
    "check": "FAIL",
    "schema": "FAIL",
    "dupes": "FAIL",
    "stats": "PASS"
  },
  "verdict": "FAIL",
  "complete": true
}
```

Reproducibility, verified: running the same command twice on the
same input produces the same `file.sha256`, the same verdicts and the
same `policy_sha256` (only `generated_at` differs); changing a single
byte of the input changes `file.sha256`. The full transcript of this
check ships in the project's test evidence.

## How it compares

As of December 2026, stated as plainly as we can manage — this tool
does *less* than the frameworks below, on purpose:

| Tool | What it is | Where jsonl-doctor differs |
| --- | --- | --- |
| **datasets-lint** | The closest lightweight competitor — "ruff for training data": MinHash/LSH near-duplicates, contamination, PII, schema checks, 0/1/2 exit codes, SARIF output, a GitHub Action. | It requires a pip install with dependencies, and it ships a `--fix` mode that rewrites your data. jsonl-doctor is zero-dependency (copy the directory and run) and strictly read-only: it renders verdicts, it never edits the dataset. |
| **jq** | A JSON query and transformation language; `jq empty` doubles as a syntax check. | jq answers "does it parse?". It has no schema inference, de-duplication, contamination or credential checks, and no dataset-level verdict. |
| **jsonlkit** | A Node CLI for JSONL: validation against 7 fine-tuning formats, a fix command, exact de-duplication (whole-record SHA-1 or by key), stats. | Its dedupe has no near-duplicate layer; schema inference is listed on its site as "Planned for v0.2", not yet shipped; no contamination or credential scanning; checks run as separate commands with no combined gate verdict or manifest. |
| **Data-Juicer** | Alibaba's data-processing framework: 200+ operators composed via YAML recipes, producing transformed datasets, up to Ray clusters. | It is a processing framework, not a read-only gate. Its contamination filter (added in v1.6.3, 2026-11-24) *removes* rows rather than reporting per-pair evidence, and the dependency stack is heavy for checking one file. |
| **Presidio** | Microsoft's PII detection and redaction engine — an SDK to integrate into your own code, with NER models via spaCy/transformers. | An integration library, not a standalone read-only file gate: you write and host the code that runs it. jsonl-doctor's credential scan is pattern-only and far narrower — and runs anywhere Python does, with nothing to install. |
| **Great Expectations / Pandera** | Organisation-grade data-quality frameworks for DataFrames and SQL: expectation suites, checkpoints, generated documentation. | They validate tables, not JSONL record streams, and need project setup and configuration. jsonl-doctor is one command against one file, with LLM-data-specific checks (near-duplicates, contamination, credentials) they do not offer. |

The wedge, honestly stated: if you need data *processed*, use a
framework. If you need a file *judged* — in CI, on a laptop, in an
air-gapped room, with no install step and a receipt you can re-verify
later — that is the job this tool is built for.

## Memory profile

No blanket claims: the memory behaviour differs per check.

| Check | What is held in memory |
| --- | --- |
| `check`, `schema`, `secrets` | One line at a time, plus counters and the findings list. Effectively flat in file size. |
| `stats` | One line at a time, plus one integer per line (retained for the length distribution) and the field counter. Grows slowly with line count. |
| `dupes`, `report` | The de-duplication index: one canonical-form hash and one 64-bit fingerprint per record, plus banding buckets. Grows linearly with **record count** (a small constant per record), not with file size in bytes. |
| `contaminate` | Both sides' unit fingerprints, plus an inverted character n-gram index over the benchmark side. Grows with the number of compared texts. |

Two boundaries apply everywhere: whole lines are read into memory one
at a time, so a single line of N bytes costs roughly N bytes while it
is processed (there is no enforced per-line cap); and candidate sets
have hard caps — exceeding one marks the scan `INCOMPLETE` (exit 2)
instead of silently truncating the evidence.

## How it works

**SimHash near-duplicate detection.** Each record's text is tokenised
(word tokens, or character bigrams for CJK-heavy text in `auto` mode).
Every token is hashed to 64 bits with MD5 — deliberately *not*
Python's built-in `hash()`, whose per-process random salt would make
fingerprints differ between runs; output is verified stable across
`PYTHONHASHSEED` values by the test suite. For each bit position,
tokens vote +weight / −weight depending on their hash bit (weights
are token frequencies); the sign of each of the 64 accumulators
becomes one bit of the record's fingerprint (Charikar's SimHash).
Similarity is `1 − hamming_distance / 64`.

**Banded candidate generation.** Comparing all pairs is O(n²). The
fingerprint is split into at least *k+1* bands, where *k* is the
maximum Hamming distance the threshold allows: two fingerprints
within distance *k* differ in at most *k* bands, so at least one band
is identical — banding therefore returns a guaranteed superset of
the pairs a brute-force scan would accept, and every candidate is
then verified with the exact similarity. Banding changes the cost,
never the result; the test suite asserts the equivalence against
brute force on small samples.

**Schema inference.** One pass records, for each top-level field, how
many object records contain it and which JSON types its values take.
A field seen in every record becomes `required`; a field whose
values are only `int` and `float` resolves to `number`; a field with
heterogeneous types resolves to `any`.

**Contamination layers.** Exact and normalised-exact matching are
hash lookups over the compared texts. The fragment layer builds an
inverted index of the benchmark texts' character n-grams (over
normalised text) and reports, per pair, the share of the benchmark
text's n-grams that occur in the dataset text — a coverage number,
not a similarity score. The near layer reuses the SimHash banding
machinery across the two files.

**Credential scanning.** Five rule families (see
[secrets](#secrets--credential-shapes)) matched per line. Matches
are attributed to a top-level field when the line parses as a JSON
object. Matched values are used only for attribution and overlap
suppression inside the process and are never stored in the result.

**Manifest.** During the `report` scan, a SHA-256 is updated with
each raw line's bytes as it is read; the manifest carries that hash,
the byte count actually read, the spec file's SHA-256 (taken over
the bytes read when the spec was loaded), a SHA-256 fingerprint of
the effective policy (threshold, tokenisation, strictness, spec
fingerprint), the tool and manifest versions, per-section verdicts
and a `complete` flag.

## Exit codes

One scheme for every command:

| Code | Meaning |
| --- | --- |
| 0 | The scan completed and passed. (`report` / `contaminate`: verdict PASS, or WARN without `--strict`.) |
| 1 | The gate failed: problems were found (bad lines, violations, duplicates, contamination evidence, credential shapes). |
| 2 | Usage, configuration or I/O error — **or the scan did not complete**. An incomplete scan is never exited as 0 or 1. A named field (`contaminate --train-field` / `--eval-field`, `dupes --field`) that yields no usable values on a side also counts as incomplete: a misspelled field name is reported, never silently passed. |

## Limitations

Stated plainly, with the evidence where we have it:

- **Deep rewrites escape contamination detection.** A benchmark item
  restated in mostly different words is caught by no layer (fixture
  group 3 in `tests/fixtures/` demonstrates this). Catching those
  needs embeddings or model judgement, which would break the
  zero-dependency rule; we chose the rule.
- **The near layer is probabilistic.** SimHash similarity near the
  threshold is approximate; borderline pairs can flip either way when
  the threshold moves. Exact, normalised and fragment evidence is
  deterministic.
- **The fragment layer ignores very short benchmark texts** (below
  `--min-fragment` characters, default 24): there is not enough text
  for coverage to mean anything.
- **Credential scanning is pattern-only.** Obfuscated, split or
  encoded secrets are invisible to it; novel key formats are missed
  until a rule exists; and general PII (emails, phone numbers, IBANs,
  card numbers) is out of scope entirely.
- **Duplicate JSON keys:** the parser keeps the last value (standard
  `json.loads` behaviour), and every check sees that value. The
  earlier value is not reported.
- **Non-object lines** (arrays, scalars) are valid JSON for `check`,
  counted as violations by `schema`, ignored by schema inference,
  and compared as raw/canonical text by `dupes` and `contaminate`.
- **Files are decoded as UTF-8.** A byte-order mark is tolerated;
  other encodings fail loudly (exit 2) rather than being guessed.
- **One line at a time is held whole in memory** (see
  [Memory profile](#memory-profile)); there is no per-line size cap.

## Roadmap

- ~~Banded (LSH-style) candidate generation for near-duplicates~~ —
  shipped in 0.2.0.
- ~~Benchmark contamination check~~ — shipped in 0.2.0.
- ~~Credential-shape scanning~~ — shipped in 0.2.0 (narrow scope, see
  [secrets](#secrets--credential-shapes)).
- ~~Machine-readable run manifest~~ — shipped in 0.2.0.
- Cross-file near-duplicate detection for the `dupes` command
  (today it compares within one file; `contaminate` covers the
  cross-file case for benchmarks).
- Token-budget rough estimates in `stats` (character/word-based
  approximations per field, clearly labelled as estimates).
- Reading from standard input (`-`) for use in shell pipelines.
- General PII detection (emails, phone numbers, IBANs, card
  numbers): deliberately **not** in the `secrets` command today —
  pattern-only detection there produces false confidence; it will
  only land with checksum validation and an honest precision story.
- Additional spec constraints (string patterns, numeric ranges) in
  schema files.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). The test suite runs on the
standard library alone:

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
