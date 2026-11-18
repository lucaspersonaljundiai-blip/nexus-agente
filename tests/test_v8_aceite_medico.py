import hashlib
import hmac
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.v8_atendimento import Atendimento, FUSO
from scripts.v8_entrega import Entrega


class AceiteMedicoV8(unittest.TestCase):
    def setUp(self):
        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.paciente = Entrega(Path(pasta.name) / "fila.db", sessao="atendimento", linha="10000", destinatario="20000")
        self.nia = Atendimento()
        self.hora = datetime(2028, 3, 21, 14, 15, tzinfo=FUSO)
        self.chave = b"chave-ficticia-exclusiva-do-teste" * 2
        self.abertura = self.nia.receber("Oi")
        self.intermediarias = []
        for valor in ("por texto", "confirmar", "Limpeza", "trocar", "Revisão", "confirmar",
                      "Retorno", "confirmar", "Não", "confirmar"):
            self.intermediarias.extend(self.nia.receber(valor))
        self.intermediarias.extend(self.nia.disponibilizar([self.hora]))
        self.intermediarias.extend(self.nia.receber("14:15"))
        self.encerramento = self.nia.receber("confirmo")

    def encaminhar(self):
        fila = self.paciente.solicitar_revisao_medica(self.nia, telefone_medico="30000")
        def enviar(destino, texto, opcoes):
            self.assertEqual(destino, "30000")
            self.assertIn("Revisão", texto)
            self.assertIn("21 de março de 2028", texto)
            self.assertEqual(opcoes, ("Aprovar pedido", "Recusar pedido"))
            return "wamid.pedido-medico"
        self.assertTrue(fila.despachar_proximo(enviar_audio=None, enviar_texto=enviar))
        novamente = self.paciente.solicitar_revisao_medica(self.nia, telefone_medico="30000")
        self.assertIsNone(novamente.reservar_envio())

    def decidir(self, opcao, medico="30000", referencia="wamid.pedido-medico"):
        mensagem = dict(id="wamid.decisao", type="interactive", context={"id": referencia},
                        interactive={"type": "button_reply", "button_reply": {"id":"b1", "title":opcao}})
        mensagem["from"] = medico
        valor = dict(messaging_product="whatsapp", metadata={"phone_number_id":"10000"}, messages=[mensagem])
        corpo = json.dumps(dict(object="whatsapp_business_account", entry=[{"changes":[{"field":"messages","value":valor}]}])).encode()
        assinatura = "sha256=" + hmac.new(self.chave, corpo, hashlib.sha256).hexdigest()
        return self.paciente.receber_decisao_medica(self.nia, corpo, assinatura, chave_meta=self.chave)

    def test_aviso_so_na_abertura_e_no_fim_e_aceite_antes_de_notificar(self):
        self.assertIn("médico aprovar", self.abertura[0].texto)
        self.assertTrue(all("médico" not in m.texto and "ainda aguarda" not in m.texto for m in self.intermediarias))
        self.assertIn("aguarda a confirmação do médico", self.encerramento[0].texto)
        self.assertEqual(self.nia.receber("confirmar"), [])
        self.encaminhar()
        for op, remetente, referencia in (("Aprovar pedido", "20000", "wamid.pedido-medico"),
                ("Aprovar pedido", "30000", "wamid.outro-pedido"), ("Não sei", "30000", "wamid.pedido-medico")):
            self.assertEqual(self.decidir(op, remetente, referencia), [])
            with self.assertRaises(ValueError):
                self.paciente.comunicar_reserva_verificada(self.nia, self.hora)
        self.assertEqual(self.decidir("Aprovar pedido"), [])
        self.assertIsNone(self.paciente.reservar_envio())
        saida = self.paciente.comunicar_reserva_verificada(self.nia, self.hora)
        self.assertEqual([m.canal for m in saida], ["audio", "texto"])
        self.assertIn("Agendamento confirmado", saida[0].texto)
        self.assertIn("14 horas e 15 minutos", saida[0].texto)
        self.assertEqual(self.paciente.comunicar_reserva_verificada(self.nia, self.hora), [])
        self.assertEqual(self.paciente.reservar_envio().mensagem, saida[0])

    def test_recusa_reabre_oferta_sem_confirmar_consulta(self):
        self.encaminhar()
        resposta = self.decidir("Recusar pedido")
        self.assertIn("outras opções", resposta[0].texto)
        self.assertEqual(self.nia.etapa, "consulta_agenda")
        self.assertEqual(self.decidir("Aprovar pedido"), [])
        with self.assertRaises(ValueError):
            self.paciente.comunicar_reserva_verificada(self.nia, self.hora)
        self.assertEqual(self.paciente.reservar_envio().mensagem, resposta[0])

    def test_briefing_usa_respostas_finais_e_entra_uma_vez_na_fila_do_medico(self):
        dez_minutos_antes = self.hora - timedelta(minutes=10)
        self.encaminhar()
        self.assertIsNone(self.paciente.preparar_briefing_medico(self.nia, agora=dez_minutos_antes))
        self.decidir("Aprovar pedido")
        self.assertIsNone(self.paciente.preparar_briefing_medico(self.nia, agora=dez_minutos_antes))
        self.paciente.comunicar_reserva_verificada(self.nia, self.hora)
        self.assertIsNone(self.paciente.preparar_briefing_medico(
            self.nia, agora=dez_minutos_antes - timedelta(seconds=1)))
        fila = self.paciente.preparar_briefing_medico(self.nia, agora=dez_minutos_antes)

        def capturar(destino, texto, opcoes):
            self.assertEqual(destino, "30000")
            self.assertEqual(texto.splitlines(), [
                "Briefing da consulta", "Motivo da consulta: Revisão",
                "Tipo de consulta: Retorno", "Exames: Não pretende apresentar",
            ])
            self.assertEqual(opcoes, ())
            return "wamid.briefing"

        self.assertTrue(fila.despachar_proximo(enviar_audio=None, enviar_texto=capturar))
        novamente = self.paciente.preparar_briefing_medico(self.nia, agora=dez_minutos_antes)
        self.assertIsNone(novamente.reservar_envio())
        self.assertIsNone(self.paciente.preparar_briefing_medico(self.nia, agora=self.hora))
