"""Tests owned by Trinity for the documentary acceptance inventory only."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from trinity_acceptance import EvidenceContractError, evaluate, main

SHA = "a" * 40
URL = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39942755956"


def example(records=None):
    return {"schema_version": 1, "base_commit": SHA,
            "records": records if records is not None else []}


def record(gate=1, environment="offline_mock", result="passed", url=URL, commit=SHA):
    item = {"gate": gate, "environment": environment, "result": result, "commit": commit}
    if result != "not_run":
        item["evidence_url"] = url
    return item


class TrinityAcceptanceTests(unittest.TestCase):
    def assertInvalid(self, manifest):
        with self.assertRaises(EvidenceContractError):
            evaluate(manifest)

    def test_empty_manifest_never_approves(self):
        report = evaluate(example())
        self.assertEqual(len(report["gates"]), 10)
        self.assertEqual(report["documentary_counts"], {"no_evidence": 10})
        self.assertFalse(report["automatic_approval_performed"])

    def test_mock_pass_is_only_local(self):
        result = evaluate(example([record(gate=2)]))
        self.assertEqual(result["gates"][1]["documentary_status"], "local_only")
        self.assertEqual(result["gates"][0]["documentary_status"], "no_evidence")

    def test_provider_pass_is_unverified_claim(self):
        records = [record(gate=i, environment="provider_sandbox") for i in range(1, 11)]
        report = evaluate(example(records))
        self.assertEqual(report["documentary_counts"],
                         {"provider_claim_needs_independent_review": 10})
        self.assertFalse(report["automatic_approval_performed"])
        self.assertTrue(report["human_review_and_external_correlation_required"])

    def test_failure_takes_priority_even_with_another_pass(self):
        records = [record(1, result="failed"), record(1, "provider_sandbox", "passed")]
        report = evaluate(example(records))
        self.assertEqual(report["gates"][0]["documentary_status"], "failure_reported")

    def test_explicit_not_run_is_distinct_from_no_evidence(self):
        report = evaluate(example([record(3, result="not_run")]))
        self.assertEqual(report["gates"][2]["documentary_status"], "not_executed")
        self.assertEqual(report["gates"][3]["documentary_status"], "no_evidence")

    def test_reject_unknown_fields_to_avoid_raw_patient_data(self):
        item = record()
        item["patient_name"] = "FAKE NAME"
        self.assertInvalid(example([item]))
        manifest = example()
        manifest["credentials"] = "not-a-secret"
        self.assertInvalid(manifest)

    def test_reject_invalid_base_or_record_sha(self):
        self.assertInvalid({"schema_version": 1, "base_commit": "short", "records": []})
        self.assertInvalid(example([record(commit="short")]))

    def test_reject_extra_or_missing_manifest_keys(self):
        self.assertInvalid({"schema_version": 1, "base_commit": SHA})
        self.assertInvalid([example()])
        self.assertInvalid({"schema_version": True, "base_commit": SHA, "records": []})

    def test_reject_gate_zero_eleven_or_boolean(self):
        for gate in (0, 11, True, "1"):
            with self.subTest(gate=gate):
                self.assertInvalid(example([record(gate=gate)]))

    def test_reject_unknown_environment_and_result(self):
        self.assertInvalid(example([record(environment="production")]))
        self.assertInvalid(example([record(result="approved")]))

    def test_reject_non_string_metadata(self):
        for key in ("environment", "result"):
            with self.subTest(key=key):
                item = record()
                item[key] = ["passed"]
                self.assertInvalid(example([item]))

    def test_reject_url_outside_repo_and_bearer_query(self):
        for url in (
            "http://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47",
            "https://evil.example/lucaspersonaljundiai-blip/nexus-agente/issues/47",
            "https://github.com.attacker.com/lucaspersonaljundiai-blip/nexus-agente/issues/47",
            "https://github.com/elsewhere/nexus-agente/issues/47",
            URL + "?token=sensitive",
            URL + "#access_token=123",
            "https://user:password@github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47",
            "https://github.com/lucaspersonaljundiai-blip/nexus-agente/../other/issues/1",
            "https://github.com/lucaspersonaljundiai-blip/nexus-agente/%2e%2e/other/issues/1",
        ):
            with self.subTest(url=url):
                self.assertInvalid(example([record(url=url)]))

    def test_reject_duplicate_record(self):
        item = record()
        self.assertInvalid(example([item, dict(item)]))

    def test_reject_mismatched_sha_in_immutable_commit_url(self):
        url = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/commit/" + "b" * 40
        self.assertInvalid(example([record(url=url)]))

    def test_reject_mismatched_sha_in_immutable_blob_url(self):
        url = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
               + "b" * 40 + "/docs/example.json")
        self.assertInvalid(example([record(url=url)]))

    def test_accept_matching_sha_in_immutable_url_without_approval(self):
        prefix = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
        for route in ("commit/" + SHA.upper(), "blob/" + SHA.upper() + "/docs/example.json"):
            with self.subTest(route=route):
                report = evaluate(example([record(url=prefix + route)]))
                self.assertEqual(report["gates"][0]["documentary_status"], "local_only")
                self.assertFalse(report["automatic_approval_performed"])

    def test_cli_rejects_immutable_link_sha_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "mismatched.json"
            url = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/commit/" + "b" * 40
            path.write_text(json.dumps(example([record(url=url)])), encoding="utf-8")
            out, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn("b" * 40, errors.getvalue())

    def test_reject_unbounded_manifest(self):
        self.assertInvalid(example([record()] * 101))

    def test_not_run_cannot_pretend_to_supply_link(self):
        item = record(result="not_run")
        item["evidence_url"] = URL
        self.assertInvalid(example([item]))

    def test_cli_json_and_exit_status_only_validate_structure(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "audit.json"
            path.write_text(json.dumps(example([record()])), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(path)])
            self.assertEqual(status, 0)
            self.assertFalse(json.loads(out.getvalue())["automatic_approval_performed"])

    def test_cli_rejects_duplicate_json_keys_before_classification(self):
        # Python's default json.loads silently keeps the last occurrence of a
        # duplicate key; "failed" must never disappear behind "passed".
        valid = json.dumps(example([record()]))
        duplicate_result = valid.replace('"result": "passed"',
                                         '"result": "failed", "result": "passed"', 1)
        duplicate_escaped_key = valid.replace('"result": "passed"',
                                              '"result": "failed", "res\\u0075lt": "passed"', 1)
        duplicate_root = valid.replace('"records": [', '"records": [], "records": [', 1)
        for name, raw in (("result", duplicate_result),
                          ("escaped_key", duplicate_escaped_key),
                          ("root", duplicate_root)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "ambiguous.json"
                path.write_text(raw, encoding="utf-8")
                out, errors = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
                    status = main([str(path)])
                self.assertEqual(status, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("duplicate JSON object key", errors.getvalue())
                self.assertNotIn("failed", errors.getvalue())

    def test_reject_raw_whitespace_control_and_backslash_in_evidence_url(self):
        clean = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/47"
        ambiguous_urls = (
            " " + clean,
            "\n" + clean,
            clean + "\t",
            clean.replace("github.com", "git\thub.com"),
            clean.replace("/issues/", "/iss\nues/"),
            clean + "\\fragment",
            clean + " raw",
            clean + "\x7f",
        )
        for url in ambiguous_urls:
            with self.subTest(repr_url=repr(url)):
                self.assertInvalid(example([record(url=url)]))

    def test_reject_percent_encoded_controls_and_backslash_in_path(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
                + SHA + "/docs/")
        # The raw URL contains no control character. urlsplit + unquote
        # previously decoded these into ambiguous file paths.
        for suffix in ("file%00.json", "file%09.json", "file%0A.json",
                       "file%0D.json", "file%7F.json", "file%5C.json",
                       "file%C2%A0.json", "file%E2%80%A8.json"):
            with self.subTest(suffix=suffix):
                self.assertInvalid(example([record(url=base + suffix)]))
        # A normal percent-encoded space in a GitHub blob filename is allowed.
        report = evaluate(example([record(url=base + "a%20b.json")]))
        self.assertEqual(report["gates"][0]["documentary_status"], "local_only")
        self.assertFalse(report["automatic_approval_performed"])

    def test_reject_malformed_percent_escapes_in_evidence_url(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
                + SHA + "/docs/")
        for suffix in ("file%GG.json", "file%2.json", "file%2G.json", "file%.json"):
            with self.subTest(suffix=suffix):
                self.assertInvalid(example([record(url=base + suffix)]))

    def test_reject_invalid_utf8_in_percent_encoded_evidence_path(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
                + SHA + "/docs/")
        for suffix in ("file%FF.json", "file%C3%28.json", "file%E0%A0.json"):
            with self.subTest(suffix=suffix):
                self.assertInvalid(example([record(url=base + suffix)]))

    def test_allow_valid_percent_encodings_without_e2e_approval(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
                + SHA + "/docs/")
        for suffix in ("file%20name.json", "caf%C3%A9.json", "literal%25name.json"):
            with self.subTest(suffix=suffix):
                report = evaluate(example([record(url=base + suffix,
                                                  environment="provider_sandbox")]))
                self.assertEqual(report["gates"][0]["documentary_status"],
                                 "provider_claim_needs_independent_review")
                self.assertFalse(report["automatic_approval_performed"])

    def test_cli_rejects_invalid_utf8_link_without_echo(self):
        bad = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
               "blob/" + SHA + "/docs/file%FF.json")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "invalid-utf8.json"
            path.write_text(json.dumps(example([record(url=bad)])), encoding="utf-8")
            out, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(bad, errors.getvalue())

    def test_cli_rejects_percent_encoded_control_without_echoing_link(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "encoded-control.json"
            bad = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
                   "blob/" + SHA + "/docs/file%0A.json")
            path.write_text(json.dumps(example([record(url=bad)])), encoding="utf-8")
            out, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(bad, errors.getvalue())

    def test_canonical_urls_still_classify_as_unverified_claims(self):
        urls = (
            URL,
            "https://github.com/lucaspersonaljundiai-blip/nexus-agente/commit/" + SHA,
            "https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/" + SHA + "/docs/a%20b.json",
        )
        for url in urls:
            with self.subTest(url=url):
                result = evaluate(example([record(url=url, environment="provider_sandbox")]))
                self.assertEqual(result["gates"][0]["documentary_status"],
                                 "provider_claim_needs_independent_review")
                self.assertFalse(result["automatic_approval_performed"])

    def test_cli_rejects_control_in_url_without_echoing_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "untrusted.json"
            contaminated = URL.replace("github.com", "git\thub.com")
            path.write_text(json.dumps(example([record(url=contaminated)])), encoding="utf-8")
            out, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(contaminated, errors.getvalue())
            self.assertNotIn("\t", errors.getvalue())

    def test_cli_rejects_invalid_json_without_leaking_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.json"
            path.write_text("SENSITIVE_FAKE_TOKEN", encoding="utf-8")
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertNotIn("SENSITIVE_FAKE_TOKEN", errors.getvalue())


    def test_cli_rejects_excessive_json_integer_without_traceback(self):
        import sys

        get_limit = getattr(sys, "get_int_max_str_digits", None)
        if get_limit is None or get_limit() == 0:
            self.skipTest("interpreter has no enabled integer conversion limit")
        raw = '{"schema_version":' + '9' * (get_limit() + 1) + '}'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "untrusted.json"
            path.write_text(raw, encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(errors.getvalue(),
                             "INVALID EVIDENCE MANIFEST: unable to read valid JSON\n")
            self.assertNotIn(directory, errors.getvalue())

    def test_cli_rejects_deep_json_without_traceback(self):
        import sys

        depth = max(10000, sys.getrecursionlimit() * 10)
        raw = "[" * depth + "0" + "]" * depth
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "untrusted.json"
            path.write_text(raw, encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(errors.getvalue(),
                             "INVALID EVIDENCE MANIFEST: unable to read valid JSON\n")
            self.assertNotIn(directory, errors.getvalue())



    def test_reject_encoded_whitespace_in_commit_or_blob_ref(self):
        prefix = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
        for route in ("commit/%20", "commit/main%20bad",
                      "blob/%20/docs/example.json",
                      "blob/main%20bad/docs/example.json"):
            with self.subTest(route=route):
                self.assertInvalid(example([record(url=prefix + route)]))

    def test_encoded_space_in_blob_filename_remains_unverified_claim(self):
        url = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
               + SHA + "/docs/my%20file.json")
        report = evaluate(example([record(environment="provider_sandbox", url=url)]))
        self.assertEqual(report["gates"][0]["documentary_status"],
                         "provider_claim_needs_independent_review")
        self.assertFalse(report["automatic_approval_performed"])

    def test_reject_blob_permalink_without_file_path(self):
        base = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
        for reference in (SHA, "main"):
            with self.subTest(reference=reference):
                self.assertInvalid(example([record(url=base + reference)]))

    def test_reject_commit_permalink_with_extra_path(self):
        url = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
               "commit/" + SHA + "/unexpected")
        self.assertInvalid(example([record(url=url)]))

    def test_allow_well_shaped_blob_and_commit_evidence_links(self):
        base = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
        for path in ("commit/" + SHA, "blob/" + SHA + "/docs/file%20name.json",
                     "blob/main/docs/file.json"):
            with self.subTest(path=path):
                report = evaluate(example([record(url=base + path,
                                                  environment="provider_sandbox")]))
                self.assertEqual(report["gates"][0]["documentary_status"],
                                 "provider_claim_needs_independent_review")
                self.assertFalse(report["automatic_approval_performed"])

    def test_reject_equivalent_shas_with_case_only_difference(self):
        # Git SHA hex strings are case-insensitive: identical claims must not
        # inflate evidence_records just by switching letter case.
        first = record()
        second = record(commit=SHA.upper())
        self.assertInvalid(example([first, second]))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "case-duplicate.json"
            path.write_text(json.dumps(example([first, second])), encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("duplicate evidence record", errors.getvalue())
            self.assertNotIn(URL, errors.getvalue())

    def test_different_commit_shas_still_count_as_separate_records(self):
        result = evaluate(example([record(), record(commit="b" * 40)]))
        self.assertEqual(result["gates"][0]["evidence_records"], 2)
        self.assertEqual(result["gates"][0]["documentary_status"], "local_only")
        self.assertFalse(result["automatic_approval_performed"])


    def test_reject_literal_unicode_format_controls_in_links(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
                + SHA + "/docs/")
        for ch in ("\u200b", "\u200e", "\u202e", "\u2066"):
            with self.subTest(codepoint=hex(ord(ch))):
                self.assertInvalid(example([record(url=base + "evi" + ch + "dence.json")]))

    def test_reject_encoded_unicode_format_controls_in_links(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
                + SHA + "/docs/")
        for suffix in ("file%E2%80%8B.json", "file%E2%80%8E.json",
                       "file%E2%80%AE.json", "file%E2%81%A6.json"):
            with self.subTest(suffix=suffix):
                self.assertInvalid(example([record(url=base + suffix)]))

    def test_cli_rejects_encoded_bidi_control_without_echo(self):
        bad = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
               "blob/" + SHA + "/docs/file%E2%80%AE.json")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.json"
            path.write_text(json.dumps(example([record(url=bad)])), encoding="utf-8")
            out, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(bad, errors.getvalue())

    def test_allow_normal_unicode_file_and_encoded_space_without_approval(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/blob/"
                + SHA + "/docs/")
        for suffix in ("evidence.json", "evidence%20name.json", "caf%C3%A9.json"):
            with self.subTest(suffix=suffix):
                result = evaluate(example([record(url=base + suffix)]))
                self.assertEqual(result["gates"][0]["documentary_status"], "local_only")
                self.assertFalse(result["automatic_approval_performed"])


    def test_reject_c1_controls_and_surrogates_in_raw_evidence_urls(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
                "blob/" + SHA + "/docs/")
        for raw_char in ("\u0080", "\u009f", "\ud800"):
            with self.subTest(codepoint=ord(raw_char)):
                self.assertInvalid(example([record(url=base + "a" + raw_char + ".json")]))

    def test_reject_percent_encoded_c1_controls_in_evidence_urls(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
                "blob/" + SHA + "/docs/")
        for encoded_char in ("%C2%80", "%C2%9F"):
            with self.subTest(encoded_char=encoded_char):
                self.assertInvalid(example([record(url=base + "a" + encoded_char + ".json")]))


    def test_reject_percent_encoded_and_literal_aliases_of_same_blob(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
                "blob/" + SHA + "/docs/")
        pairs = (("test%61.json", "testa.json"),
                 ("file%2Ejson", "file.json"),
                 ("caf%C3%A9.json", "café.json"),
                 ("file%2ejson", "file%2Ejson"))
        for left, right in pairs:
            with self.subTest(left=left, right=right):
                self.assertInvalid(example([record(url=base + left),
                                            record(url=base + right)]))

    def test_reject_duplicate_commit_links_with_only_sha_case_changed(self):
        base = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/commit/"
        self.assertInvalid(example([record(url=base + SHA),
                                    record(url=base + SHA.upper())]))

    def test_preserve_different_blob_paths_and_conflicting_claims(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
                "blob/" + SHA + "/docs/")
        report = evaluate(example([record(url=base + "one.json"),
                                   record(url=base + "two.json")]))
        self.assertEqual(report["gates"][0]["evidence_records"], 2)
        report = evaluate(example([record(url=base + "one.json", result="failed"),
                                   record(url=base + "one.json", result="passed")]))
        self.assertEqual(report["gates"][0]["evidence_records"], 2)
        self.assertEqual(report["gates"][0]["documentary_status"], "failure_reported")
        self.assertFalse(report["automatic_approval_performed"])

    def test_cli_rejects_aliases_without_echoing_url(self):
        base = ("https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
                "blob/" + SHA + "/docs/")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "aliases.json"
            path.write_text(json.dumps(example([record(url=base + "file%2Ejson"),
                                                record(url=base + "file.json")])),
                            encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = main([str(path)])
            self.assertEqual(status, 2)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("duplicate evidence record", errors.getvalue())
            self.assertNotIn(base, errors.getvalue())


    def test_reject_git_ref_revision_and_glob_syntax_in_evidence_urls(self):
        prefix = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
        bad_refs = ("main%5E", "release%3Aold", "topic%3Fbad",
                    "main%40%7B1", "feature..bad", ".hidden",
                    "tag.lock", "release%2A", "x%5By", "main~1", "ends.")
        for ref in bad_refs:
            for route in ("commit/" + ref, "blob/" + ref + "/docs/test.json"):
                with self.subTest(route=route):
                    self.assertInvalid(example([record(url=prefix + route)]))

    def test_clean_git_ref_and_space_in_file_path_remain_documentary(self):
        prefix = "https://github.com/lucaspersonaljundiai-blip/nexus-agente/"
        for route in ("commit/main", "commit/release-v1.0",
                      "blob/main/docs/my%20file.json",
                      "blob/" + SHA.upper() + "/docs/caf%C3%A9.json"):
            with self.subTest(route=route):
                report = evaluate(example([record(url=prefix + route)]))
                self.assertEqual(report["gates"][0]["documentary_status"], "local_only")
                self.assertFalse(report["automatic_approval_performed"])

if __name__ == "__main__":
    unittest.main()
