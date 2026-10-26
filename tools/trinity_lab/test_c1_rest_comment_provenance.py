"""Offline synthetic REST-shape tests; timestamps follow AT060's reported values."""

import copy
import io
import json
import unittest
from unittest.mock import patch

from c1_assisted_evidence import ISSUE_URL
from c1_rest_comment_provenance import API_PREFIX, inspect_rest_comments, main
from test_c1_assisted_evidence import evidence

TIMES = ["2026-10-25T22:35:34Z", "2026-10-25T22:36:07Z",
         "2026-10-25T22:41:55Z", "2026-10-25T22:44:48Z"]


def rest_fixture():
    result = []
    for entry, instant in zip(evidence(), TIMES):
        result.append({"id": entry["id"], "url": API_PREFIX + str(entry["id"]),
                       "html_url": entry["url"], "body": entry["body"],
                       "user": entry["user"], "created_at": instant,
                       "updated_at": instant})
    return result


class RestDocumentaryChronologyTests(unittest.TestCase):
    def assert_rejected(self, callback, code=None):
        records = rest_fixture()
        callback(records)
        report = inspect_rest_comments(records)
        self.assertEqual(report["status"], "FALHA_EVIDENCIA_TEMPORAL", report)
        self.assertFalse(report["publication_intervals"], report)
        if code:
            self.assertIn(code, str(report["errors"]))

    def test_four_reported_timestamps_between_publications_only(self):
        report = inspect_rest_comments(rest_fixture())
        self.assertEqual(report["status"], "PASS_CONTATO_ASSISTIDO_COM_TEMPO_DOCUMENTAL", report)
        self.assertEqual([p["seconds_between_publications"] for p in report["publication_intervals"]], [33, 173])
        self.assertFalse(report["native_rest_fetch_performed_by_this_tool"])
        self.assertFalse(report["input_authenticity_proven_by_json"])
        self.assertFalse(report["automatic_invocation_proven"])
        self.assertFalse(report["executed_command_proven"])
        self.assertFalse(report["worker_durable_ack_proven"])

    def test_missing_created_rejected(self):
        self.assert_rejected(lambda r: r[0].pop("created_at"), "TEMPO_NAO_MENSURAVEL")

    def test_missing_updated_rejected(self):
        self.assert_rejected(lambda r: r[0].pop("updated_at"), "TEMPO_NAO_MENSURAVEL")

    def test_edit_after_creation_rejected(self):
        self.assert_rejected(lambda r: r[3].update(updated_at="2026-10-25T22:44:49Z"), "EDITADO_REQUER_REVISAO")

    def test_ack_before_request_rejected(self):
        def mutate(r):
            r[1]["created_at"] = r[1]["updated_at"] = "2026-10-25T22:35:33Z"
        self.assert_rejected(mutate, "CRONOLOGIA_INVALIDA")

    def test_wrong_rest_comment_id_rejected(self):
        self.assert_rejected(lambda r: r[0].update(url=API_PREFIX + "123"), "url de API REST")

    def test_wrong_repo_api_rejected(self):
        self.assert_rejected(lambda r: r[0].update(url=r[0]["url"].replace("/nexus-agente/", "/other/")), "url de API REST")

    def test_wrong_issue_html_rejected(self):
        self.assert_rejected(lambda r: r[2].update(html_url=r[2]["html_url"].replace("issues/134", "issues/128")), "html_url REST")

    def test_html_url_and_id_mismatch_rejected(self):
        self.assert_rejected(lambda r: r[1].update(id=123), "html_url REST")

    def test_invalid_calendar_date_rejected(self):
        self.assert_rejected(lambda r: r[1].update(created_at="2026-02-30T22:36:07Z"), "TEMPO_NAO_MENSURAVEL")

    def test_timestamp_with_offset_rejected_fail_closed(self):
        self.assert_rejected(lambda r: r[1].update(created_at="2026-10-25T19:36:07-03:00"), "TEMPO_NAO_MENSURAVEL")

    def test_duplicated_rest_comment_rejected(self):
        def mutate(r):
            r[1] = copy.deepcopy(r[0])
        self.assert_rejected(mutate, "duplicado")

    def test_bad_rest_shape_without_user_rejected(self):
        self.assert_rejected(lambda r: r[0].update(user={}), "autor GitHub ausente")

    def test_wrong_correlation_still_rejected(self):
        self.assert_rejected(lambda r: r[3].update(body=r[3]["body"].replace("analista-skynet", "skynet-analista")), "correlation_id divergente")

    def test_blank_list_rejected(self):
        report = inspect_rest_comments([])
        self.assertEqual(report["status"], "FALHA_EVIDENCIA_TEMPORAL")

    def test_boolean_id_rejected(self):
        self.assert_rejected(lambda r: r[0].update(id=True), "id REST")

    def test_cli_exit0_with_shaped_example(self):
        inp, out = io.StringIO(json.dumps(rest_fixture())), io.StringIO()
        with patch("sys.stdin", inp), patch("sys.stdout", out):
            self.assertEqual(main(), 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "PASS_CONTATO_ASSISTIDO_COM_TEMPO_DOCUMENTAL")

    def test_cli_exit2_for_invalid_timestamp(self):
        data = rest_fixture()
        data[2]["updated_at"] = None
        inp, out = io.StringIO(json.dumps(data)), io.StringIO()
        with patch("sys.stdin", inp), patch("sys.stdout", out):
            self.assertEqual(main(), 2)


if __name__ == "__main__":
    unittest.main()
