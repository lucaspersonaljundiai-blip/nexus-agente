"""Testes offline do fluxo deterministico de atendimento odontologico NEXUS."""
import unittest

from nexus_adaptacao.whatsapp_briefing_lab import (
    start_briefing, advance_briefing,
)


class WhatsAppDentalBriefingLabTests(unittest.TestCase):
    def move(self, state, text):
        result = advance_briefing(state, text)
        self.assertEqual(result.messages_sent, 0)
        self.assertEqual(result.calendar_writes, 0)
        return result

    def test_briefing_primeira_consulta_sem_exames(self):
        start = start_briefing()
        self.assertEqual(start.status, "awaiting_motive")
        a = self.move(start.state, "avaliacao odontologica")
        b = self.move(a.state, "1")
        c = self.move(b.state, "2")
        self.assertEqual(c.status, "briefing_ready")
        self.assertEqual(c.briefing, {
            "motivo_consulta": "avaliacao odontologica",
            "tipo_consulta": "primeira_consulta",
            "possui_exames": False,
            "quais_exames": [],
        })

    def test_retorno_com_exames(self):
        a = self.move(start_briefing().state, "revisao de tratamento")
        b = self.move(a.state, "2")
        c = self.move(b.state, "1")
        d = self.move(c.state, "radiografia; tomografia")
        self.assertEqual(d.status, "briefing_ready")
        self.assertEqual(d.briefing["tipo_consulta"], "retorno")
        self.assertEqual(d.briefing["quais_exames"],
                         ["radiografia", "tomografia"])

    def test_nao_sei_exames_nao_inventa(self):
        a = self.move(start_briefing().state, "avaliacao")
        b = self.move(a.state, "1")
        c = self.move(b.state, "3")
        self.assertEqual(c.briefing["possui_exames"], None)
        self.assertEqual(c.briefing["quais_exames"], [])

    def test_escolha_invalida_nao_avanca(self):
        a = self.move(start_briefing().state, "avaliacao")
        b = self.move(a.state, "talvez")
        self.assertEqual(b.status, "invalid_choice")
        self.assertEqual(b.state, a.state)

    def test_texto_vazio_nao_avanca(self):
        s = start_briefing().state
        r = self.move(s, "  ")
        self.assertEqual(r.status, "invalid_input")
        self.assertEqual(r.state, s)

    def test_motivo_extenso_bloqueado(self):
        s = start_briefing().state
        r = self.move(s, "a" * 401)
        self.assertEqual(r.status, "invalid_input")
        self.assertEqual(r.state, s)

    def test_exames_extensos_bloqueados(self):
        s = start_briefing().state
        for msg in ("avaliacao", "1", "1"):
            s = self.move(s, msg).state
        r = self.move(s, "tomografia;" * 11)
        self.assertEqual(r.status, "invalid_input")
        self.assertEqual(r.state, s)

    def test_humano_sem_contato_externo(self):
        r = self.move(start_briefing().state, "HUMANO")
        self.assertEqual(r.status, "human_required")
        self.assertNotIn("notificado", r.reply.split("real ")[0])
        again = self.move(r.state, "avaliacao")
        self.assertEqual(again.status, "closed")

    def test_parar_reiniciar(self):
        r = self.move(start_briefing().state, "PARAR")
        self.assertEqual(r.status, "stopped")
        blocked = self.move(r.state, "avaliacao")
        self.assertEqual(blocked.status, "closed")
        restarted = self.move(r.state, "REINICIAR")
        self.assertEqual(restarted.status, "awaiting_motive")

    def test_concluido_nao_agenda_duas_vezes(self):
        s = start_briefing().state
        for msg in ("avaliacao", "2", "2"):
            r = self.move(s, msg)
            s = r.state
        repeat = self.move(s, "1")
        self.assertEqual(repeat.status, "already_complete")
        self.assertIsNone(repeat.briefing)

    def test_nao_vaza_telefone_nome_ou_identificador(self):
        s = start_briefing().state
        self.assertFalse(hasattr(s, "phone"))
        self.assertFalse(hasattr(s, "sender_id"))
        self.assertFalse(hasattr(s, "message_id"))
        self.assertFalse(hasattr(s, "patient_name"))


if __name__ == "__main__":
    unittest.main()
