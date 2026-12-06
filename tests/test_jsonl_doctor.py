"""Unit tests for jsonl-doctor (standard-library unittest only).

Run from the project root with:

    python3 -m unittest discover -s tests -v
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jsonl_doctor.cli import main
from jsonl_doctor.core import (
    build_manifest,
    check_contamination,
    check_file,
    check_schema,
    extract_texts,
    file_sha256,
    file_stats,
    find_dupes,
    full_report,
    infer_schema,
    normalize_text,
    parse_field_path,
)
from jsonl_doctor.secrets import scan_secrets
from jsonl_doctor.simhash import (
    candidate_pairs,
    detect_tokenize_mode,
    hamming_distance,
    similarity,
    simhash,
    tokenize,
)

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def write_tmp(test_case: unittest.TestCase, content: str) -> str:
    """Write *content* to a temp file removed when the test finishes."""
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    test_case.addCleanup(os.unlink, path)
    return path


class CheckTests(unittest.TestCase):
    def test_clean_file_is_ok(self):
        path = write_tmp(self, '{"a": 1}\n{"a": 2}\n')
        result = check_file(path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["valid_lines"], 2)
        self.assertEqual(result["bad_lines"], 0)

    def test_bad_lines_reported_with_line_numbers(self):
        path = write_tmp(self, '{"a": 1}\nnot json\n{"a": 3}\n{"a": \n')
        result = check_file(path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["bad_lines"], 2)
        self.assertEqual([e["line"] for e in result["errors"]], [2, 4])

    def test_blank_lines_counted_not_flagged(self):
        path = write_tmp(self, '{"a": 1}\n\n   \n{"a": 2}\n')
        result = check_file(path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["blank_lines"], 2)
        self.assertEqual(result["total_lines"], 4)


class SchemaTests(unittest.TestCase):
    SPEC = {"required": ["id", "text"], "types": {"id": "int", "text": "str"}}

    def test_conforming_records_pass(self):
        path = write_tmp(self, '{"id": 1, "text": "hello"}\n')
        result = check_schema(path, self.SPEC)
        self.assertTrue(result["ok"])
        self.assertEqual(result["records_checked"], 1)

    def test_missing_field_and_wrong_type_flagged(self):
        path = write_tmp(self, '{"id": "one"}\n{"id": 2, "text": "ok"}\n')
        result = check_schema(path, self.SPEC)
        self.assertFalse(result["ok"])
        problems = {(v["line"], v["field"]) for v in result["violations"]}
        self.assertIn((1, "id"), problems)    # wrong type
        self.assertIn((1, "text"), problems)  # missing field
        self.assertEqual(result["violation_count"], 2)

    def test_bool_is_not_an_int(self):
        path = write_tmp(self, '{"id": true, "text": "x"}\n')
        result = check_schema(path, self.SPEC)
        self.assertFalse(result["ok"])

    def test_non_object_line_flagged(self):
        path = write_tmp(self, '[1, 2, 3]\n')
        result = check_schema(path, self.SPEC)
        self.assertEqual(result["records_skipped"], 1)
        self.assertFalse(result["ok"])


class DupesTests(unittest.TestCase):
    def test_exact_duplicates_ignore_key_order(self):
        path = write_tmp(self, '{"a": 1, "b": 2}\n{"b": 2, "a": 1}\n{"a": 9}\n')
        result = find_dupes(path)
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["exact_duplicates"]), 1)
        self.assertEqual(result["exact_duplicates"][0]["lines"], [1, 2])

    def test_near_duplicates_detected(self):
        text_a = "the quick brown fox jumps over the lazy dog near the river"
        text_b = "the quick brown fox jumps over the lazy dog near a river"
        path = write_tmp(
            self,
            json.dumps({"text": text_a}) + "\n" + json.dumps({"text": text_b}) + "\n",
        )
        result = find_dupes(path, threshold=0.8)
        self.assertEqual(len(result["near_duplicates"]), 1)
        pair = result["near_duplicates"][0]
        self.assertEqual(pair["lines"], [1, 2])
        self.assertGreaterEqual(pair["similarity"], 0.8)

    def test_distinct_records_are_clean(self):
        path = write_tmp(self, '{"text": "apples and oranges"}\n'
                               '{"text": "quantum entanglement lecture notes"}\n')
        result = find_dupes(path, threshold=0.9)
        self.assertTrue(result["ok"])


class StatsTests(unittest.TestCase):
    def test_stats_counts_fields_and_lengths(self):
        path = write_tmp(self, '{"id": 1, "text": "aa"}\n{"id": 2}\nbad\n\n')
        result = file_stats(path)
        self.assertEqual(result["total_lines"], 4)
        self.assertEqual(result["blank_lines"], 1)
        self.assertEqual(result["parsed_lines"], 2)
        self.assertEqual(result["bad_lines"], 1)
        self.assertEqual(result["field_counts"], {"id": 2, "text": 1})
        self.assertEqual(result["line_length_chars"]["min"], 3)
        self.assertFalse(result["ok"])


class SimHashTests(unittest.TestCase):
    def test_identical_texts_have_similarity_one(self):
        fp = simhash("some sample text for hashing")
        self.assertEqual(hamming_distance(fp, fp), 0)
        self.assertEqual(similarity(fp, fp), 1.0)

    def test_similar_texts_score_higher_than_unrelated(self):
        base = simhash("the quick brown fox jumps over the lazy dog")
        close = simhash("the quick brown fox leaps over the lazy dog")
        far = simhash("stocks rallied after the central bank announcement")
        self.assertGreater(similarity(base, close), similarity(base, far))


def run_cli(argv: list[str]) -> int:
    """Run the CLI with stdout/stderr captured; return its exit code."""
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        return main(argv)


class InferTests(unittest.TestCase):
    def test_infers_types_required_and_rates(self):
        path = write_tmp(
            self,
            '{"id": 1, "text": "a", "score": 0.5}\n'
            '{"id": 2, "text": "b"}\n'
            '{"id": 3, "text": "c", "score": 2}\n',
        )
        spec = infer_schema(path)
        self.assertEqual(spec["records_seen"], 3)
        self.assertEqual(spec["required"], ["id", "text"])
        self.assertEqual(spec["types"]["id"], "int")
        self.assertEqual(spec["types"]["score"], "number")  # float + int mix
        self.assertAlmostEqual(
            spec["field_stats"]["score"]["occurrence_rate"], 2 / 3, places=3
        )

    def test_inferred_spec_validates_its_own_file(self):
        path = write_tmp(self, '{"id": 1, "text": "a"}\n{"id": 2, "text": "b"}\n')
        spec = infer_schema(path)
        result = check_schema(path, spec)
        self.assertTrue(result["ok"])


class ReportTests(unittest.TestCase):
    def test_clean_file_passes(self):
        path = write_tmp(self, '{"id": 1, "text": "alpha"}\n{"id": 2, "text": "beta"}\n')
        report = full_report(path)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["sections"]["schema"], "SKIPPED")

    def test_bad_json_fails(self):
        path = write_tmp(self, '{"id": 1}\nnot json\n')
        report = full_report(path)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(report["sections"]["check"], "FAIL")

    def test_near_dupes_only_warns(self):
        text_a = "the quick brown fox jumps over the lazy dog near the river"
        text_b = "the quick brown fox jumps over the lazy dog near a river"
        path = write_tmp(
            self,
            json.dumps({"text": text_a}) + "\n" + json.dumps({"text": text_b}) + "\n",
        )
        report = full_report(path, threshold=0.8)
        self.assertEqual(report["verdict"], "WARN")
        self.assertEqual(report["sections"]["dupes"], "WARN")

    def test_report_matches_standalone_checks(self):
        content = '{"id": 1, "text": "a"}\n{"id": 1, "text": "a"}\nbroken\n'
        path = write_tmp(self, content)
        report = full_report(path)
        self.assertEqual(report["check"]["bad_lines"],
                         check_file(path)["bad_lines"])
        standalone = find_dupes(path)
        self.assertEqual(report["dupes"]["records"], standalone["records"])
        self.assertEqual(len(report["dupes"]["exact_duplicates"]),
                         len(standalone["exact_duplicates"]))


class CliTests(unittest.TestCase):
    def test_check_exit_codes(self):
        good = write_tmp(self, '{"a": 1}\n')
        bad = write_tmp(self, '{"a": 1}\noops\n')
        self.assertEqual(run_cli(["check", good]), 0)
        self.assertEqual(run_cli(["check", bad]), 1)

    def test_missing_file_exit_code_2(self):
        self.assertEqual(run_cli(["check", "/nonexistent/file.jsonl"]), 2)

    def test_json_output_mode(self):
        path = write_tmp(self, '{"a": 1}\n')
        self.assertEqual(run_cli(["stats", path, "--json"]), 0)

    def test_schema_infer_exit_code(self):
        path = write_tmp(self, '{"id": 1, "text": "a"}\n')
        self.assertEqual(run_cli(["schema", path, "--infer"]), 0)

    def test_schema_without_spec_or_infer_is_error(self):
        path = write_tmp(self, '{"id": 1}\n')
        self.assertEqual(run_cli(["schema", path]), 2)

    def test_report_exit_codes(self):
        good = write_tmp(self, '{"id": 1, "text": "alpha"}\n')
        bad = write_tmp(self, '{"id": 1}\nbroken\n')
        self.assertEqual(run_cli(["report", good]), 0)
        self.assertEqual(run_cli(["report", bad]), 1)


class TokenizeModeTests(unittest.TestCase):
    def test_word_mode_tokens(self):
        self.assertEqual(tokenize("Hello, World 42", "word"),
                         ["hello", "world", "42"])

    def test_char_mode_bigrams(self):
        self.assertEqual(tokenize("abcd", "char"), ["ab", "bc", "cd"])

    def test_auto_detects_cjk(self):
        self.assertEqual(detect_tokenize_mode("机器学习需要大量数据"), "char")
        self.assertEqual(detect_tokenize_mode("machine learning data"), "word")

    def test_cjk_near_dupes_found_in_auto_mode(self):
        path = os.path.join(FIXTURES, "cjk-emoji.jsonl")
        result = find_dupes(path, threshold=0.8)
        pairs = {tuple(p["lines"]) for p in result["near_duplicates"]}
        self.assertIn((1, 2), pairs)


class BandingTests(unittest.TestCase):
    TEXTS = [
        "the quick brown fox jumps over the lazy dog",
        "the quick brown fox leaps over the lazy dog",
        "stocks rallied after the central bank announcement",
        "a completely unrelated sentence about cooking pasta",
        "the quick brown fox jumps over the lazy dog again",
        "quantum entanglement lecture notes for physics students",
    ]

    def test_candidate_pairs_match_brute_force(self):
        fps = [simhash(t) for t in self.TEXTS]
        for threshold in (0.95, 0.9, 0.8, 0.7):
            brute = {(i, j) for i in range(len(fps))
                     for j in range(i + 1, len(fps))
                     if similarity(fps[i], fps[j]) >= threshold}
            self.assertLessEqual(brute, candidate_pairs(fps, threshold))

    def test_threshold_one_only_identical(self):
        fps = [simhash("same text"), simhash("same text"),
               simhash("other text")]
        pairs = candidate_pairs(fps, 1.0)
        verified = {(i, j) for (i, j) in pairs
                    if similarity(fps[i], fps[j]) >= 1.0}
        self.assertEqual(verified, {(0, 1)})


class DupesFieldTests(unittest.TestCase):
    def test_field_mode_ignores_id_differences(self):
        path = write_tmp(
            self,
            '{"id": 1, "text": "shared body text here"}\n'
            '{"id": 99, "text": "shared body text here"}\n')
        whole = find_dupes(path)
        self.assertTrue(whole["ok"])  # whole records differ (id)
        by_field = find_dupes(path, field="text")
        self.assertFalse(by_field["ok"])
        self.assertEqual(len(by_field["exact_duplicates"]), 1)
        self.assertEqual(by_field["skipped_lines"], 0)

    def test_field_mode_skips_missing_and_non_string(self):
        path = write_tmp(
            self,
            '{"id": 1, "text": "kept"}\n'
            '{"id": 2}\n'
            '{"id": 3, "text": 42}\n'
            'not json\n')
        result = find_dupes(path, field="text")
        self.assertEqual(result["records"], 1)
        self.assertEqual(result["skipped_lines"], 3)

    def test_field_path_with_wildcard(self):
        record = {"messages": [{"role": "user", "content": "hello"},
                               {"role": "assistant", "content": "hi"}]}
        texts = extract_texts(record, parse_field_path("messages[*].content"))
        self.assertEqual(texts, ["hello", "hi"])


class FalseGreenRegressionTests(unittest.TestCase):
    """A misspelled field name must never look like a clean scan.

    Regression tests for the false-green defect: ``contaminate`` and
    ``dupes --field`` used to report PASS / OK with exit code 0 when
    the named field extracted zero usable values (e.g. asking for
    ``text`` in a file whose field is actually ``question``).
    """

    EVAL = os.path.join(FIXTURES, "contam-eval.jsonl")
    TRAIN = os.path.join(FIXTURES, "contam-train.jsonl")

    def test_contaminate_wrong_train_field_is_incomplete(self):
        result = check_contamination(self.TRAIN, [self.EVAL],
                                     train_field="text",
                                     eval_field="question")
        self.assertFalse(result["complete"])
        self.assertEqual(result["verdict"], "INCOMPLETE")
        self.assertFalse(result["ok"])
        self.assertIn("dataset field 'text'",
                      result["incomplete_reason"])

    def test_contaminate_wrong_eval_field_is_incomplete(self):
        result = check_contamination(self.TRAIN, [self.EVAL],
                                     train_field="question",
                                     eval_field="text")
        self.assertFalse(result["complete"])
        self.assertEqual(result["verdict"], "INCOMPLETE")
        self.assertFalse(result["ok"])
        self.assertIn("benchmark field 'text'",
                      result["incomplete_reason"])

    def test_contaminate_wrong_field_exit_code_2(self):
        self.assertEqual(
            run_cli(["contaminate", self.TRAIN, "--benchmark", self.EVAL,
                     "--train-field", "text",
                     "--eval-field", "question"]), 2)
        self.assertEqual(
            run_cli(["contaminate", self.TRAIN, "--benchmark", self.EVAL,
                     "--train-field", "question",
                     "--eval-field", "text"]), 2)

    def test_dupes_wrong_field_is_incomplete(self):
        path = write_tmp(
            self,
            '{"id": 1, "text": "shared body text here"}\n'
            '{"id": 2, "text": "another body of text here"}\n')
        result = find_dupes(path, field="nosuchfield")
        self.assertEqual(result["records"], 0)
        self.assertFalse(result["complete"])
        self.assertFalse(result["ok"])
        self.assertIn("'nosuchfield'", result["incomplete_reason"])
        self.assertEqual(
            run_cli(["dupes", path, "--field", "nosuchfield"]), 2)

    def test_dupes_correct_field_verdicts_unchanged(self):
        dup = write_tmp(
            self,
            '{"id": 1, "text": "shared body text here"}\n'
            '{"id": 99, "text": "shared body text here"}\n')
        self.assertEqual(run_cli(["dupes", dup, "--field", "text"]), 1)
        clean = write_tmp(
            self,
            '{"id": 1, "text": "first unique body of text"}\n'
            '{"id": 2, "text": "second entirely different text"}\n')
        self.assertEqual(run_cli(["dupes", clean, "--field", "text"]), 0)

    def test_report_dupes_incomplete_propagates(self):
        # Force the near-duplicate candidate cap so the report's
        # dupes section cannot finish; the overall report must then
        # be incomplete (complete=False, verdict INCOMPLETE, exit 2),
        # never an overall PASS.
        from jsonl_doctor import core as core_module
        path = write_tmp(
            self,
            '{"id": 1, "text": "identical body text"}\n'
            '{"id": 2, "text": "identical body text"}\n')
        original = core_module.MAX_CANDIDATE_PAIRS
        core_module.MAX_CANDIDATE_PAIRS = 0
        try:
            report = full_report(path)
            rc = run_cli(["report", path])
        finally:
            core_module.MAX_CANDIDATE_PAIRS = original
        self.assertFalse(report["complete"])
        self.assertEqual(report["sections"]["dupes"], "INCOMPLETE")
        self.assertEqual(report["verdict"], "INCOMPLETE")
        self.assertFalse(report["ok"])
        self.assertEqual(rc, 2)


class ContaminateTests(unittest.TestCase):
    EVAL = os.path.join(FIXTURES, "contam-eval.jsonl")
    TRAIN = os.path.join(FIXTURES, "contam-train.jsonl")

    def run_fixture(self, **kw):
        kw.setdefault("train_field", "question")
        kw.setdefault("eval_field", "question")
        return check_contamination(self.TRAIN, [self.EVAL], **kw)

    def test_exact_copy_caught(self):
        result = self.run_fixture()
        lines = {m["dataset_line"] for m in result["exact_matches"]}
        self.assertIn(1, lines)
        self.assertEqual(result["verdict"], "FAIL")

    def test_light_edit_caught_by_fragment_and_near(self):
        result = self.run_fixture()
        frag = {m["dataset_line"] for m in result["fragment_matches"]}
        near = {m["dataset_line"] for m in result["near_matches"]}
        self.assertIn(2, frag | near)

    def test_embedded_copy_caught_by_fragment_not_near(self):
        result = self.run_fixture()
        frag = {m["dataset_line"]: m for m in result["fragment_matches"]}
        near = {m["dataset_line"] for m in result["near_matches"]}
        self.assertIn(5, frag)
        self.assertGreaterEqual(frag[5]["score"], 0.99)
        self.assertNotIn(5, near)

    def test_deep_rewrite_not_caught(self):
        # Documented limitation, asserted so the README claim stays true.
        result = self.run_fixture()
        for layer in ("exact_matches", "normalized_matches",
                      "near_matches", "fragment_matches"):
            lines = {m["dataset_line"] for m in result[layer]}
            self.assertNotIn(3, lines, layer)

    def test_same_template_unrelated_not_flagged(self):
        result = self.run_fixture()
        for layer in ("exact_matches", "normalized_matches",
                      "near_matches", "fragment_matches"):
            lines = {m["dataset_line"] for m in result[layer]}
            self.assertNotIn(4, lines, layer)
            self.assertNotIn(6, lines, layer)

    def test_normalized_layer_catches_case_and_punctuation(self):
        bench = write_tmp(self, '{"q": "What is the Capital of France?"}\n')
        train = write_tmp(self, '{"q": "what is the capital of france"}\n')
        result = check_contamination(train, [bench], train_field="q",
                                     eval_field="q")
        self.assertEqual(len(result["exact_matches"]), 0)
        self.assertEqual(len(result["normalized_matches"]), 1)

    def test_missing_fields_counted_as_skipped(self):
        bench = write_tmp(self, '{"q": "hello there world"}\n{"other": 1}\n')
        train = write_tmp(self, '{"q": "hello there world"}\n{"other": 2}\n')
        result = check_contamination(train, [bench], train_field="q",
                                     eval_field="q")
        self.assertEqual(result["dataset_skipped"], 1)
        self.assertEqual(result["benchmark_skipped"], 1)
        self.assertEqual(len(result["exact_matches"]), 1)

    def test_near_only_is_warn_not_fail(self):
        bench = write_tmp(
            self, '{"q": "the quick brown fox jumps over the lazy dog '
                  'near the river bank today"}\n')
        train = write_tmp(
            self, '{"q": "the quick brown fox jumps over the lazy dog '
                  'near a river bank today"}\n')
        result = check_contamination(train, [bench], train_field="q",
                                     eval_field="q", threshold=0.8,
                                     fragment_threshold=1.1)
        self.assertEqual(result["verdict"], "WARN")
        self.assertTrue(result["ok"])

    def test_normalize_text_rules(self):
        self.assertEqual(normalize_text("  Hello,   WORLD! "), "hello world")


class SecretsTests(unittest.TestCase):
    def test_each_rule_detected_with_field(self):
        path = write_tmp(
            self,
            '{"cfg": "api_key = sk-demo0000000000000000000000abcd"}\n'
            '{"note": "key AKIAIOSFODNN7EXAMPLE was used"}\n'
            '{"tok": "ghp_000000000000000000000000000000000000"}\n'
            '{"mat": "-----BEGIN PRIVATE KEY-----"}\n'
            '{"db": "password: demo-password-123"}\n'
            '{"clean": "nothing to see here"}\n')
        result = scan_secrets(path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["counts"], {
            "aws_access_key": 1,
            "generic_credential_assignment": 1,
            "github_token": 1,
            "openai_key": 1,
            "private_key_header": 1,
        })
        fields = {f["rule"]: f["field"] for f in result["findings"]}
        self.assertEqual(fields["openai_key"], "cfg")
        self.assertEqual(fields["aws_access_key"], "note")

    def test_values_never_echoed(self):
        secret = "sk-liveexample00000000000000000000zzzz"
        path = write_tmp(self, json.dumps({"k": secret}) + "\n")
        result = scan_secrets(path)
        self.assertNotIn(secret, json.dumps(result))
        self.assertNotIn("liveexample", json.dumps(result))

    def test_general_pii_out_of_scope(self):
        # By design (see README): emails / phone numbers are not
        # flagged by the credential-shape scanner.
        path = write_tmp(
            self, '{"contact": "someone@example.com", '
                  '"phone": "+1 202 555 0143"}\n')
        result = scan_secrets(path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["total_findings"], 0)

    def test_clean_file_ok(self):
        path = write_tmp(self, '{"text": "an ordinary record"}\n')
        self.assertTrue(scan_secrets(path)["ok"])


class ManifestTests(unittest.TestCase):
    def test_manifest_pins_scan_hash_and_policy(self):
        path = write_tmp(self, '{"id": 1, "text": "alpha"}\n')
        report = full_report(path)
        self.assertEqual(report["sha256"], file_sha256(path))
        manifest = build_manifest(report, policy={"threshold": 0.9})
        self.assertEqual(manifest["file"]["sha256"], file_sha256(path))
        self.assertEqual(manifest["file"]["bytes"], os.path.getsize(path))
        self.assertEqual(manifest["tool_version"], "0.2.0")
        self.assertTrue(manifest["complete"])
        other = build_manifest(report, policy={"threshold": 0.8})
        self.assertNotEqual(manifest["policy_sha256"],
                            other["policy_sha256"])

    def test_one_byte_change_changes_hash(self):
        path_a = write_tmp(self, '{"id": 1}\n')
        path_b = write_tmp(self, '{"id": 2}\n')
        self.assertNotEqual(full_report(path_a)["sha256"],
                            full_report(path_b)["sha256"])

    def test_manifest_spec_fingerprint(self):
        data = write_tmp(self, '{"id": 1, "text": "a"}\n')
        spec_path = write_tmp(self, '{"required": ["id"], "types": {}}')
        from jsonl_doctor.core import load_schema_fingerprint
        spec, sha = load_schema_fingerprint(spec_path)
        self.assertEqual(sha, file_sha256(spec_path))
        report = full_report(data, spec=spec)
        manifest = build_manifest(report, spec_path=spec_path,
                                  spec_sha256=sha, policy={})
        self.assertEqual(manifest["spec"]["sha256"], sha)


class RobustnessTests(unittest.TestCase):
    def test_empty_file(self):
        result = check_file(os.path.join(FIXTURES, "empty.jsonl"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["total_lines"], 0)

    def test_array_and_scalar_lines(self):
        path = os.path.join(FIXTURES, "array-lines.jsonl")
        self.assertTrue(check_file(path)["ok"])  # all valid JSON
        result = check_schema(path, {"required": ["id"], "types": {}})
        self.assertEqual(result["records_skipped"], 5)
        self.assertEqual(result["records_checked"], 1)

    def test_long_line(self):
        result = file_stats(os.path.join(FIXTURES, "long-line.jsonl"))
        self.assertGreater(result["line_length_chars"]["max"], 100_000)
        self.assertTrue(result["ok"])

    def test_duplicate_keys_last_value_wins(self):
        path = os.path.join(FIXTURES, "duplicate-keys.jsonl")
        spec = infer_schema(path)
        self.assertEqual(spec["types"]["id"], "str")  # second id wins

    def test_bom_file_parses(self):
        result = check_file(os.path.join(FIXTURES, "bom.jsonl"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["valid_lines"], 2)

    def test_crlf_file_parses(self):
        result = check_file(os.path.join(FIXTURES, "crlf.jsonl"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["valid_lines"], 2)
        self.assertEqual(result["total_lines"], 2)


class CliV020Tests(unittest.TestCase):
    def test_contaminate_exit_codes(self):
        evalp = os.path.join(FIXTURES, "contam-eval.jsonl")
        trainp = os.path.join(FIXTURES, "contam-train.jsonl")
        clean = write_tmp(self, '{"question": "A totally fresh question '
                                'about ocean tides and moon phases?"}\n')
        self.assertEqual(run_cli(["contaminate", trainp, "--benchmark", evalp,
                                  "--train-field", "question",
                                  "--eval-field", "question"]), 1)
        self.assertEqual(run_cli(["contaminate", clean, "--benchmark", evalp,
                                  "--train-field", "question",
                                  "--eval-field", "question"]), 0)
        self.assertEqual(run_cli(["contaminate", clean, "--benchmark",
                                  "/nonexistent/eval.jsonl"]), 2)

    def test_secrets_exit_code(self):
        bad = write_tmp(self, '{"k": "-----BEGIN PRIVATE KEY-----"}\n')
        self.assertEqual(run_cli(["secrets", bad]), 1)

    def test_report_manifest_written(self):
        data = write_tmp(self, '{"id": 1, "text": "alpha"}\n')
        fd, mpath = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        self.addCleanup(os.unlink, mpath)
        self.assertEqual(run_cli(["report", data, "--manifest", mpath]), 0)
        with open(mpath, encoding="utf-8") as handle:
            manifest = json.load(handle)
        self.assertEqual(manifest["manifest_version"], 1)
        self.assertEqual(manifest["verdict"], "PASS")
        self.assertIn("policy_sha256", manifest)


class ProcessStabilityTests(unittest.TestCase):
    ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

    def _run_module(self, seed: str, argv: list[str]) -> str:
        import subprocess
        env = dict(os.environ, PYTHONHASHSEED=seed,
                   PYTHONPATH=os.path.abspath(self.ROOT))
        proc = subprocess.run(
            [sys.executable, "-m", "jsonl_doctor", *argv],
            capture_output=True, text=True, env=env, cwd=self.ROOT)
        return proc.stdout

    def test_python_m_entry_point(self):
        out = self._run_module("0", ["check", "examples/sample.jsonl"])
        self.assertIn("Total lines: 11", out)

    def test_output_stable_across_hash_seeds(self):
        argv = ["report", "examples/sample.jsonl", "--json"]
        self.assertEqual(self._run_module("1", argv),
                         self._run_module("42", argv))


if __name__ == "__main__":
    unittest.main()
