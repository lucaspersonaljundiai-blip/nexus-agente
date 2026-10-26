"""Offline regression of structured fields in issue #134; bodies abridged."""

import copy
import io
import json
import unittest
from unittest.mock import patch

from c1_assisted_evidence import ISSUE_URL, inspect_comments, main

LOGIN = "lucaspersonaljundiai-blip"
CID1 = "nexus-contact-skynet-analista-20261025T223506Z"
CID2 = "nexus-contact-analista-skynet-20261025T224133Z"


def comment(number, body, login=LOGIN):
    return {"id": number, "url": f"{ISSUE_URL}#issuecomment-{number}",
            "body": body, "user": {"login": login}}


def evidence():
    return [
        comment(6404353280, "origem: Skynet\ndestinatário: Analista\ntipo: TESTE_ASSISTIDO\ncorrelation_id: " + CID1),
        comment(6404359090, "ANALISTA | ACK ASSISTIDO — RECEBIDO\ncorrelation_id: " + CID1 +
                "\nmensagem_original: " + ISSUE_URL + "#issuecomment-6404353280"),
        comment(6404418764, "origem: Analista\ndestinatário: Skynet\ntipo: TESTE_ASSISTIDO\ncorrelation_id: " + CID2),
        comment(6404448564, "ACK — RECEBIDO\norigem: Skynet\ndestinatário: Analista\ntipo: ACK_ASSISTIDO\ncorrelation_id: " + CID2 +
                "\nmensagem_original: " + ISSUE_URL + "#issuecomment-6404418764"),
    ]


class AssistedEvidenceTests(unittest.TestCase):
    def test_real_ids_assisted_pass_without_autonomy(self):
        result = inspect_comments(evidence())
        self.assertEqual((result["status"], result["valid_pairs"]), ("PASS_CONTATO_ASSISTIDO", 2))
        self.assertTrue(result["github_account_shared"])
        self.assertFalse(result["independent_chat_identities_proven"])
        for key in ("automatic_invocation_proven", "executed_command_proven", "atomic_claim_proven", "worker_durable_ack_proven"):
            self.assertFalse(result[key])

    def fail_case(self, mutation):
        records = evidence()
        mutation(records)
        report = inspect_comments(records)
        self.assertEqual(report["status"], "FALHA_EVIDENCIA_ASSISTIDA", report)
        self.assertTrue(report["errors"])

    def test_mismatched_correlation_rejected(self):
        self.fail_case(lambda records: records[3].update(body=records[3]["body"].replace(CID2, CID1)))

    def test_wrong_source_link_rejected(self):
        self.fail_case(lambda records: records[3].update(body=records[3]["body"].replace("6404418764", "6404353280")))

    def test_duplicate_ack_rejected(self):
        def mutate(records):
            records.append(copy.deepcopy(records[3]))
            records[-1]["id"] = 6404448565
            records[-1]["url"] = ISSUE_URL + "#issuecomment-6404448565"
        self.fail_case(mutate)

    def test_request_reused_correlation_rejected(self):
        self.fail_case(lambda records: records[2].update(body=records[2]["body"].replace(CID2, CID1)))

    def test_missing_authenticated_author_rejected(self):
        self.fail_case(lambda records: records[0].update(user={}))

    def test_wrong_declared_ack_role_rejected(self):
        self.fail_case(lambda records: records[3].update(body=records[3]["body"].replace("origem: Skynet", "origem: Analista")))

    def test_duplicate_header_fails_closed(self):
        self.fail_case(lambda records: records[2].update(body=records[2]["body"] + "\ncorrelation_id: " + CID2))

    def test_duplicate_request_rejected(self):
        def mutate(records):
            records[2] = copy.deepcopy(records[0]); records[2]["id"] = 6404418764
            records[2]["url"] = ISSUE_URL + "#issuecomment-6404418764"
        self.fail_case(mutate)

    def test_cross_repo_link_rejected(self):
        self.fail_case(lambda records: records[1].update(body=records[1]["body"].replace("/issues/134#", "/issues/128#")))

    def test_distinct_github_accounts_do_not_prove_agents(self):
        records = evidence()
        records[3]["user"] = {"login": "some-other-login"}
        result = inspect_comments(records)
        self.assertEqual(result["status"], "PASS_CONTATO_ASSISTIDO")
        self.assertFalse(result["github_account_shared"])
        self.assertFalse(result["independent_chat_identities_proven"])

    def test_empty_snapshot_fails_closed(self):
        self.assertEqual(inspect_comments([])["status"], "FALHA_EVIDENCIA_ASSISTIDA")

    def test_cli_exit_and_no_upgrade(self):
        inp, out = io.StringIO(json.dumps(evidence())), io.StringIO()
        with patch("sys.stdin", inp), patch("sys.stdout", out):
            self.assertEqual(main(), 0)
        self.assertFalse(json.loads(out.getvalue())["automatic_invocation_proven"])

    def test_negated_ack_headers_rejected(self):
        for index in (1, 3):
            with self.subTest(index=index):
                self.fail_case(lambda records, idx=index: records[idx].update(
                    body=records[idx]["body"].replace("— RECEBIDO", "— NÃO RECEBIDO")
                ))

    def test_negated_ack_with_receipt_in_prose_rejected(self):
        def mutate(records):
            records[3]["body"] = records[3]["body"].replace(
                "ACK — RECEBIDO", "ACK — NÃO RECEBIDO"
            ) + "\nRecebido aparece apenas em explicação, não na confirmação."
        self.fail_case(mutate)

    def test_conflicting_structured_status_rejected(self):
        self.fail_case(lambda records: records[3].update(
            body=records[3]["body"] + "\nstatus: REJEITADO"
        ))

    def test_affirmative_structured_status_allowed_without_header(self):
        records = evidence()
        records[3]["body"] = records[3]["body"].replace(
            "ACK — RECEBIDO\n", ""
        ) + "\nstatus: RECEBIDO"
        self.assertEqual(inspect_comments(records)["status"], "PASS_CONTATO_ASSISTIDO")

    def test_header_negation_overrides_structured_status(self):
        def mutate(records):
            records[3]["body"] = records[3]["body"].replace(
                "ACK — RECEBIDO", "ACK — NÃO RECEBIDO"
            ) + "\nstatus: RECEBIDO"
        self.fail_case(mutate)

    def test_bad_id_fails_closed(self):
        self.fail_case(lambda records: records[0].update(id=123))


    def test_ack_header_and_origem_mismatch_rejected(self):
        # The historical second ACK has origem: Skynet. Spoofing a conflicting
        # ANALISTA header must not silently let origem override that claim.
        self.fail_case(lambda records: records[3].update(
            body=records[3]["body"].replace(
                "ACK — RECEBIDO", "ANALISTA | ACK ASSISTIDO — RECEBIDO"
            )
        ))

    def test_ack_header_and_origem_consistent_allowed(self):
        records = evidence()
        records[3]["body"] = records[3]["body"].replace(
            "ACK — RECEBIDO", "SKYNET | ACK ASSISTIDO — RECEBIDO"
        )
        verdict = inspect_comments(records)
        self.assertEqual(verdict["status"], "PASS_CONTATO_ASSISTIDO", verdict)
        self.assertFalse(verdict["automatic_invocation_proven"])


    def test_request_cannot_masquerade_as_ack_in_header(self):
        for header in ("ACK — RECEBIDO", "ACK — NÃO RECEBIDO",
                       "SKYNET | ACK ASSISTIDO — RECEBIDO"):
            with self.subTest(header=header):
                self.fail_case(lambda records, h=header: records[0].update(
                    body=h + "\n" + records[0]["body"]
                ))

    def test_blank_lines_do_not_hide_request_ack_conflict(self):
        self.fail_case(lambda records: records[0].update(
            body="\n\nACK — NÃO RECEBIDO\n" + records[0]["body"]
        ))

    def test_request_prose_may_mention_ack_after_fields(self):
        records = evidence()
        records[0]["body"] += "\nNota: ACK será enviado depois."
        self.assertEqual(inspect_comments(records)["status"], "PASS_CONTATO_ASSISTIDO")


    def test_markdown_ack_heading_cannot_masquerade_as_request(self):
        for header in ("# ACK — NÃO RECEBIDO", "## ACK — RECEBIDO",
                       "###### SKYNET | ACK ASSISTIDO — RECEBIDO"):
            with self.subTest(header=header):
                self.fail_case(lambda records, h=header: records[0].update(
                    body=h + "\n" + records[0]["body"]
                ))

    def test_non_ack_markdown_heading_still_allowed_in_request(self):
        records = evidence()
        records[0]["body"] = "# Solicitação assistida\n" + records[0]["body"]
        verdict = inspect_comments(records)
        self.assertEqual(verdict["status"], "PASS_CONTATO_ASSISTIDO", verdict)




    def test_blank_prefixed_negative_ack_with_positive_status_rejected(self):
        self.fail_case(lambda records: records[3].update(
            body="\n\n" + records[3]["body"].replace(
                "ACK — RECEBIDO", "ACK — NÃO RECEBIDO"
            ) + "\nstatus: RECEBIDO"
        ))

    def test_blank_prefixed_ack_actor_conflict_rejected(self):
        self.fail_case(lambda records: records[3].update(
            body="\n" + records[3]["body"].replace(
                "ACK — RECEBIDO", "ANALISTA | ACK ASSISTIDO — RECEBIDO"
            ) + "\nstatus: RECEBIDO"
        ))

    def test_valid_ack_with_leading_blanks_and_positive_status_allowed(self):
        records = evidence()
        records[3]["body"] = "\n\n" + records[3]["body"] + "\nstatus: RECEBIDO"
        verdict = inspect_comments(records)
        self.assertEqual((verdict["status"], verdict["valid_pairs"]),
                         ("PASS_CONTATO_ASSISTIDO", 2), verdict)


    def test_negative_receipt_heading_cannot_be_overridden_by_status(self):
        # No literal ACK: the previous parser trusted status: RECEBIDO
        # and falsely classified these clearly negative receipts as PASS.
        for heading in ("NÃO RECEBIDO", "NAO RECEBIDO",
                        "SKYNET | NÃO RECEBIDO", "## NÃO RECEBIDO"):
            with self.subTest(heading=heading):
                self.fail_case(lambda records, h=heading: records[3].update(
                    body=h + "\n" + records[3]["body"].replace(
                        "ACK — RECEBIDO\n", ""
                    ) + "\nstatus: RECEBIDO"
                ))


if __name__ == "__main__":
    unittest.main()
