"""Trinity-only, offline regression guards for the *acceptance runbook*.

These textual guards protect audit criteria; they do NOT execute a scenario,
validate a provider/DB, approve a gate, or supersede independent review.
The explicit override supports testing the guards against synthetic fixtures.
"""
from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

RUNBOOK = (Path(__file__).resolve().parent.parent / "docs" /
           "TRINITY_FIRST_E2E_WITNESS_RUNBOOK_20261023.md")
MATRIX = "## Matriz de testemunho: apenas evidências da mesma jornada"
FORM = "## Formulário de parecer sanitizado"


def _between(text: str, start: str, end: str) -> str:
    """Read a named section, never accidentally accepting text from elsewhere."""
    if text.count(start) != 1 or text.count(end) != 1:
        raise AssertionError("runbook section markers missing or duplicated")
    a = text.index(start) + len(start)
    b = text.index(end, a)
    return text[a:b]


def _gate_rows(text: str, *, form: bool) -> list[tuple[int, str]]:
    if form:
        part = _between(text, FORM, "## Divisão e próximo bloqueio")
        pattern = r"^\| G(\d{2}) \|([^\n]*)$"
    else:
        part = _between(text, MATRIX, "## Como adjudicar sem falsos positivos")
        pattern = r"^\| (\d{2}) \|([^\n]*)$"
    return [(int(gate), body) for gate, body in re.findall(pattern, part, re.M)]


def _form_detail(text: str, number: int) -> str:
    part = _between(text, FORM, "## Divisão e próximo bloqueio")
    matches = re.findall(r"^\| G" + f"{number:02d}" + r" /([^\n]*)$", part, re.M)
    if not matches:
        raise AssertionError("gate detail row missing")
    return "\n".join(matches)


def _gate(text: str, number: int, *, form: bool = False) -> str:
    matches = [body for gate, body in _gate_rows(text, form=form)
               if gate == number]
    if len(matches) != 1:
        raise AssertionError("gate row missing or duplicated")
    return matches[0]


def _require_pending_report_form(text: str) -> None:
    """Reject forged gate statuses; check Status, not the review column."""
    rows = _gate_rows(text, form=True)
    if [gate for gate, _ in rows] != list(range(1, 11)):
        raise AssertionError("expected exactly G01-G10 report rows")
    if any(row.split("|")[0].strip() != "PENDENTE" for _, row in rows):
        raise AssertionError("non-pending status in report form")


class TrinityWitnessRunbookContractTests(unittest.TestCase):
    """Strictly documentary gates; test against checked-in runbook by default."""

    @classmethod
    def setUpClass(cls) -> None:
        path = Path(os.environ.get("TRINITY_RUNBOOK_PATH", str(RUNBOOK)))
        cls.document = path.read_text(encoding="utf-8")

    def test_witness_matrix_exactly_ten_pending_gates(self):
        rows = _gate_rows(self.document, form=False)
        self.assertEqual([gate for gate, _ in rows], list(range(1, 11)))
        self.assertTrue(all(row.split("|")[-2].strip() == "PENDENTE" for _, row in rows))

    def test_report_form_exactly_ten_pending_gates(self):
        _require_pending_report_form(self.document)

    def test_report_form_rejects_mutated_status_with_pending_review(self):
        # The last column may remain PENDENTE while Status is forged PASSOU.
        for number in range(1, 11):
            pattern = rf"^(\| G{number:02d} \|) PENDENTE (\|[^\n]*)$"
            altered, count = re.subn(pattern, r"\1 PASSOU \2",
                                     self.document, count=1, flags=re.M)
            with self.subTest(gate=number):
                self.assertEqual(count, 1)
                rows = _gate_rows(altered, form=True)
                self.assertEqual([gate for gate, _ in rows], list(range(1, 11)))
                self.assertTrue(all(row.split("|")[-2].strip() == "PENDENTE"
                                    for _, row in rows))
                with self.assertRaisesRegex(AssertionError, "non-pending status"):
                    _require_pending_report_form(altered)

    def test_g01_requires_committed_business_operation_and_independent_read(self):
        line = _gate(self.document, 1).lower()
        for term in ("postgresql", "commit", "leitura posterior", "conexão/transação independente", "replay"):
            with self.subTest(term=term):
                self.assertIn(term, line)
        form = _form_detail(self.document, 1).lower()
        self.assertIn("commit", form)
        self.assertIn("outra transação/conexão", form)

    def test_g07_requires_same_patient_outbound_and_separate_professional_receipt(self):
        line = _gate(self.document, 7).lower()
        for term in ("paciente fictício", "postgresql", "meta", "recibo", "mesma saída", "profissional fictício"):
            with self.subTest(term=term):
                self.assertIn(term, line)
        form = _form_detail(self.document, 7).lower()
        self.assertIn("paciente fictício", form)
        self.assertIn("mesma saída", form)
        self.assertIn("recibo", form)
        self.assertIn("profissional", form)

    def test_g01_g07_chain_and_limits_are_explicit(self):
        part = _between(self.document, "**Subcritérios transacionais G01/G07", "### Duas decisões distintas")
        for term in ("run_id", "inbound_id", "commit pg", "leitura posterior", "outbox", "provider_message_id", "recibo", "falha de hardware"):
            with self.subTest(term=term):
                self.assertIn(term, part.lower())

    def test_preflight_permission_is_distinct_from_postrun_pilot_approval(self):
        part = _between(self.document, "### Duas decisões distintas", "## Checklist operacional")
        self.assertIn("LIBERADO PARA TESTE EXTERNO ESPECÍFICO", part)
        self.assertIn("APROVADO PARA PILOTO OPERACIONAL", part)
        self.assertIn("dez gates PASSOU", part)
        self.assertIn("NO-GO OPERACIONAL", part)

    def test_v2_digest_is_not_provider_evidence(self):
        self.assertIn("--require-v2", self.document)
        self.assertIn("manifest_digest_binding_verified=true", self.document)
        self.assertIn("provider_correlation_verified=false", self.document)
        self.assertIn("não prova autoria", self.document.lower())

    def test_security_responsibilities_and_human_signoff(self):
        part = _between(self.document, "## Divisão e próximo bloqueio", "## Verificação deste documento")
        for name in ("Skynet:", "Morpheus:", "Trinity:"):
            self.assertIn(name, part)
        self.assertIn("sign-off humano", self.document.lower())
        self.assertIn("não publicar telefone", self.document.lower())

    def test_guard_detects_removal_of_pg_commit(self):
        altered = re.sub(r"\x60?COMMIT\x60? de negócio concluído", "transação apenas iniciada",
                         self.document, count=1)
        self.assertNotEqual(altered, self.document)
        self.assertNotIn("commit", _gate(altered, 1).lower())

    def test_guard_detects_removal_of_patient_reply(self):
        altered = self.document.replace("Resposta única ao paciente fictício",
                                        "Resumo ao profissional fictício", 1)
        self.assertNotEqual(altered, self.document)
        self.assertNotIn("paciente fictício", _gate(altered, 7).lower())

    def test_guard_detects_missing_matrix_gate(self):
        altered = re.sub(r"^\| 08 \|[^\n]*\n", "", self.document,
                         count=1, flags=re.M)
        self.assertNotEqual(altered, self.document)
        self.assertEqual(len(_gate_rows(altered, form=False)), 9)


if __name__ == "__main__":
    unittest.main()
