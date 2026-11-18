import unittest
from datetime import datetime, timedelta

from scripts.v8_atendimento import Atendimento, FUSO


class EnsaioV8(unittest.TestCase):
    def setUp(self):
        self.nia = Atendimento()
        self.inicio = datetime(2026, 11, 19, 10, 30, tzinfo=FUSO)
        self.livres = [self.inicio + timedelta(days=d, hours=h) for d in (0, 1) for h in (0, 2)]

    def responder(self, *entradas):
        for entrada in entradas:
            saida = self.nia.receber(entrada)
        return saida

    def test_voz_com_correcao_e_confirmacao(self):
        self.assertEqual(self.nia.etapa, "aguardando_paciente")
        primeira = self.responder("Olá")
        self.assertEqual([m.canal for m in primeira], ["audio", "texto"])
        self.responder("por voz", "confirmar")
        erro = self.responder("Limpeza")
        self.assertIn("limpeza", erro[0].texto)
        self.responder("trocar", "Avaliação", "confirmar", "primeira consulta", "confirmar",
                       "sim", "confirmar", "radiografia", "confirmar")
        quadros = self.nia.disponibilizar(self.livres)
        self.assertEqual(len(quadros), 2)
        self.responder("outro dia")
        resumo = self.responder("10:30")
        self.assertIn("20 de novembro", resumo[0].texto)
        self.assertIn("Radiografia", resumo[0].texto)
        self.assertNotIn("Limpeza", resumo[0].texto)
        self.responder("talvez")
        self.assertEqual(self.nia.etapa, "confirmacao")
        self.responder("sim, confirmo")
        with self.assertRaises(ValueError):
            self.nia.reserva_verificada(self.inicio)
        self.assertEqual(self.nia.etapa, "aguardando_medico")
        with self.assertRaises(ValueError):
            self.nia.reserva_verificada(self.livres[2])
        self.assertEqual(self.responder("sim"), [])

    def test_texto_um_quadro_por_dia(self):
        self.assertEqual([m.canal for m in self.responder("Oi, quero marcar um horário")], ["audio", "texto"])
        for entrada in ("texto", "confirmar", "Revisão", "confirmar", "retorno", "confirmar", "não", "confirmar"):
            self.assertEqual([m.canal for m in self.responder(entrada)], ["texto"])
        saida = self.nia.disponibilizar(list(reversed(self.livres)))
        self.assertEqual([m.canal for m in saida], ["texto", "texto"])
        self.assertEqual(saida[0].texto.splitlines(), ["19/11/2026", "10:30", "12:30"])
        self.assertEqual(saida[1].texto.splitlines(), ["20/11/2026", "10:30", "12:30"])
        self.responder("10:30")
        self.assertEqual(self.nia.etapa, "horario")
        self.assertEqual([m.canal for m in self.responder(saida[1].opcoes[1])], ["texto"])
        self.assertEqual(self.nia.escolha, self.livres[3])
        self.responder("corrigir", saida[0].opcoes[0])
        self.assertEqual(self.nia.escolha, self.inicio)

    def test_sem_disponibilidade(self):
        self.responder("Oi", "voz", "confirmar", "avaliação", "confirmar",
                       "retorno", "confirmar", "não sei", "confirmar")
        self.assertIn("Não encontrei", self.nia.disponibilizar([])[0].texto)
        self.assertIsNone(self.nia.escolha)

    def test_horarios_de_uma_consulta_iteravel_aparecem_em_cada_quadro(self):
        self.responder("Oi", "texto", "confirmar", "avaliação", "confirmar",
                       "retorno", "confirmar", "não", "confirmar")
        horarios = iter([*reversed(self.livres), self.inicio])
        quadros = self.nia.disponibilizar(horarios)
        self.assertEqual([m.texto.splitlines() for m in quadros if m.canal == "texto"],
                         [["19/11/2026", "10:30", "12:30"], ["20/11/2026", "10:30", "12:30"]])

    def test_sim_da_triagem_nao_confirma_reserva(self):
        self.responder("Oi", "voz", "confirmar", "avaliação", "confirmar",
                       "retorno", "confirmar", "sim", "confirmar")
        self.assertEqual(self.nia.etapa, "exam_kind")
        with self.assertRaises(ValueError):
            self.nia.reserva_verificada(self.inicio)
