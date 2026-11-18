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
        self.assertIn("*21/03/2028 às 14:15*", saida[1].texto)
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

    def test_briefing_automatico_preserva_a_escolha_final_apos_reinicio(self):
        dez_minutos_antes = self.hora - timedelta(minutes=10)
        agora = dez_minutos_antes
        vigente = True
        envios = []

        def capturar(destino, texto, opcoes):
            envios.append((destino, texto, opcoes))
            return "wamid.briefing"

        def consultar_reserva(pedido, horario):
            self.assertEqual(pedido, self.nia.pedido_medico)
            self.assertEqual(horario, self.hora)
            return vigente

        def ciclo(fila):
            return fila.despachar_briefings(
                relogio=lambda: agora, reserva_vigente=consultar_reserva, enviar_texto=capturar,
            )

        self.encaminhar()
        self.assertEqual(ciclo(self.paciente), 0)
        self.decidir("Aprovar pedido")
        self.assertEqual(ciclo(self.paciente), 0)
        self.paciente.comunicar_reserva_verificada(self.nia, self.hora)

        linha, destinatario = self.paciente.identidade
        reiniciada = Entrega(self.paciente.caminho, sessao=self.paciente.sessao, linha=linha,
                             destinatario=destinatario)
        agora = dez_minutos_antes - timedelta(seconds=1)
        self.assertEqual(ciclo(reiniciada), 0)
        agora = dez_minutos_antes
        vigente = False
        self.assertEqual(ciclo(reiniciada), 0)
        vigente = True
        self.assertEqual(ciclo(reiniciada), 1)
        self.assertEqual(ciclo(reiniciada), 0)
        self.assertEqual(envios, [("30000", "Briefing da consulta\nMotivo da consulta: Revisão\n"
                                            "Tipo de consulta: Retorno\nExames: Não pretende apresentar", ())])

        fila_medico = Entrega(self.paciente.caminho, sessao=f"briefing-{self.nia.pedido_medico}",
                             linha=linha, destinatario="30000")
        status = {"id": "wamid.briefing", "recipient_id": "30000", "status": "delivered"}
        valor = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": linha},
                 "statuses": [status]}
        corpo = json.dumps({"object": "whatsapp_business_account",
                            "entry": [{"changes": [{"field": "messages", "value": valor}]}]}).encode()
        assinatura = "sha256=" + hmac.new(self.chave, corpo, hashlib.sha256).hexdigest()
        fila_medico.registrar_webhook(corpo, assinatura, chave_meta=self.chave)
        with fila_medico.conexao() as banco:
            estado = banco.execute("SELECT estado FROM v8_envios WHERE sessao=?",
                                   (fila_medico.sessao,)).fetchone()
        self.assertEqual(estado, ("concluido",))

        agora = self.hora
        self.assertEqual(ciclo(reiniciada), 0)

    def test_briefing_expira_mesmo_se_o_primeiro_ciclo_for_apos_o_horario(self):
        self.encaminhar()
        self.decidir("Aprovar pedido")
        self.paciente.comunicar_reserva_verificada(self.nia, self.hora)
        self.assertEqual(self.paciente.despachar_briefings(
            relogio=lambda: self.hora, reserva_vigente=lambda *_: self.fail("Reserva expirada"),
            enviar_texto=lambda *_: self.fail("Envio fora da janela"),
        ), 0)
