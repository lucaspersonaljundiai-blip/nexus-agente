"""Testes offline com duas pessoas fictícias disputando as mesmas vagas."""
import unittest
from concurrent.futures import ThreadPoolExecutor

from nexus_adaptacao.two_tester_booking_lab import (
    TwoTesterBookingLab, MockSlot,
)

A = "mock.tester.a"
B = "mock.tester.b"
SLOTS = (
    MockSlot("mock.slot.manha", "Terça-feira 09:00 (FICTÍCIO)"),
    MockSlot("mock.slot.tarde", "Terça-feira 14:00 (FICTÍCIO)"),
)


def lab():
    return TwoTesterBookingLab(testers=(A, B), slots=SLOTS)


def run_intake(instance, tester):
    first = instance.begin(tester)
    assert first.status == "awaiting_motive"
    for i, answer in enumerate(("avaliacao ficticia", "1", "2"), 1):
        turn = instance.receive(tester=tester, message_id=f"mock.message.{tester[-1]}{i}",
                                message=answer)
    assert turn.status == "choose_slot"
    return turn


class TwoTesterBookingLabTests(unittest.TestCase):
    def test_dois_participantes_com_briefing_independente(self):
        instance = lab()
        a = run_intake(instance, A)
        b = run_intake(instance, B)
        self.assertEqual(a.briefing["tipo_consulta"], "primeira_consulta")
        self.assertEqual(b.briefing["tipo_consulta"], "primeira_consulta")
        summary = instance.summary()
        self.assertEqual(summary["testers_started"], 2)
        self.assertEqual(summary["fictional_slots_booked"], 0)
        self.assertEqual(summary["whatsapp_messages_sent"], 0)

    def test_disputa_mesmo_horario_exige_reescolha(self):
        instance = lab()
        run_intake(instance, A)
        run_intake(instance, B)
        for tester in (A, B):
            picked = instance.receive(tester=tester,
                                      message_id=f"mock.message.{tester[-1]}4",
                                      message="1")
            self.assertEqual(picked.slot_id, SLOTS[0].slot_id)
            self.assertEqual(picked.status, "awaiting_confirmation")
        winner = instance.receive(tester=A, message_id="mock.message.a5",
                                  message="CONFIRMAR")
        loser = instance.receive(tester=B, message_id="mock.message.b5",
                                 message="CONFIRMAR")
        self.assertEqual(winner.status, "confirmed_simulated")
        self.assertEqual(loser.status, "slot_taken")
        second = instance.receive(tester=B, message_id="mock.message.b6",
                                  message="1")
        self.assertEqual(second.slot_id, SLOTS[1].slot_id)
        result = instance.receive(tester=B, message_id="mock.message.b7",
                                  message="CONFIRMAR")
        self.assertEqual(result.status, "confirmed_simulated")
        self.assertNotEqual(winner.slot_id, result.slot_id)
        self.assertEqual(instance.summary()["fictional_slots_booked"], 2)
        self.assertEqual(instance.summary()["confirmed_testers"], 2)
        self.assertTrue(instance.summary()["no_double_bookings"])

    def test_duas_confirmacoes_concorrentes_mesma_vaga(self):
        instance = lab()
        run_intake(instance, A)
        run_intake(instance, B)
        for tester in (A, B):
            instance.receive(tester=tester,
                             message_id=f"mock.message.{tester[-1]}4",
                             message="1")
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [
                pool.submit(instance.receive, tester=tester,
                            message_id=f"mock.message.{tester[-1]}5",
                            message="CONFIRMAR")
                for tester in (A, B)
            ]
            statuses = [task.result().status for task in tasks]
        self.assertCountEqual(statuses, ["confirmed_simulated", "slot_taken"])
        self.assertEqual(instance.summary()["fictional_slots_booked"], 1)

    def test_repeticao_identica_nao_muda_estado(self):
        instance = lab()
        run_intake(instance, A)
        one = instance.receive(tester=A, message_id="mock.message.a4",
                               message="1")
        dup = instance.receive(tester=A, message_id="mock.message.a4",
                               message="1")
        self.assertEqual(one, dup)
        confirmed = instance.receive(tester=A, message_id="mock.message.a5",
                                     message="CONFIRMAR")
        duplicate = instance.receive(tester=A, message_id="mock.message.a5",
                                     message="CONFIRMAR")
        self.assertEqual(confirmed, duplicate)
        self.assertEqual(instance.summary()["fictional_slots_booked"], 1)

    def test_id_reutilizado_com_outro_conteudo_bloqueado(self):
        instance = lab()
        run_intake(instance, A)
        instance.receive(tester=A, message_id="mock.message.a4", message="1")
        with self.assertRaises(ValueError):
            instance.receive(tester=A, message_id="mock.message.a4",
                             message="2")

    def test_remetente_nao_autorizado_bloqueado(self):
        instance = lab()
        with self.assertRaises(PermissionError):
            instance.begin("mock.tester.desconhecido")

    def test_pessoa_nao_pode_confirmar_duas_vagas(self):
        instance = lab()
        run_intake(instance, A)
        instance.receive(tester=A, message_id="mock.message.a4", message="1")
        instance.receive(tester=A, message_id="mock.message.a5",
                         message="CONFIRMAR")
        second = instance.receive(tester=A, message_id="mock.message.a6",
                                  message="2")
        self.assertEqual(second.status, "already_booked")
        self.assertEqual(instance.summary()["fictional_slots_booked"], 1)

    def test_humano_ou_parar_nao_notifica_ninguem(self):
        instance = lab()
        instance.begin(A)
        paused = instance.receive(tester=A, message_id="mock.message.a1",
                                  message="HUMANO")
        self.assertEqual(paused.status, "human_required")
        self.assertEqual(paused.whatsapp_messages_sent, 0)
        self.assertEqual(instance.summary()["fictional_slots_booked"], 0)

    def test_proibido_agenda_externa_e_gastos(self):
        instance = lab()
        run_intake(instance, A)
        instance.receive(tester=A, message_id="mock.message.a4", message="1")
        turn = instance.receive(tester=A, message_id="mock.message.a5",
                                message="CONFIRMAR")
        self.assertEqual(turn.whatsapp_messages_sent, 0)
        self.assertEqual(turn.calendar_events_created, 0)
        self.assertEqual(turn.paid_ai_requests, 0)
        self.assertFalse(instance.summary()["external_integration_enabled"])


if __name__ == "__main__":
    unittest.main()
