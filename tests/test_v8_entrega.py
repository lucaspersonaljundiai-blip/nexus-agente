import hmac
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts.v8_atendimento import Atendimento
from scripts.v8_entrega import Entrega


class EntregaV8(unittest.TestCase):
    def setUp(self):
        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.arquivo = Path(pasta.name) / "ensaio.sqlite3"
        self.identidade = dict(sessao="sessao-a", linha="10000", destinatario="20000")
        self.entrega = Entrega(self.arquivo, **self.identidade)
        self.mensagens = Atendimento().receber("Oi")
        self.entrega.enfileirar("primeira-mensagem", self.mensagens)

    def status(self, estado, provedor="wamid.audio-1", destinatario="20000", adulterar=False):
        chave = b"t" * 32
        valor = dict(messaging_product="whatsapp", metadata={"phone_number_id": "10000"},
                     statuses=[dict(id=provedor, status=estado, recipient_id=destinatario)])
        corpo = json.dumps(dict(object="whatsapp_business_account", entry=[
            {"changes": [{"field": "messages", "value": valor}]}
        ])).encode()
        assinatura = "sha256=" + hmac.new(chave, corpo, "sha256").hexdigest()
        if adulterar:
            corpo += b" "
        self.entrega.registrar_webhook(corpo, assinatura, chave_meta=chave)

    def test_aguarda_audio_da_pessoa_certa_e_envia_texto_uma_vez(self):
        audio = self.entrega.reservar_envio()
        self.assertEqual(audio.mensagem.canal, "audio")
        self.assertIsNone(self.entrega.reservar_envio())
        self.entrega.aceito(audio.posicao, "wamid.audio-1")
        self.status("sent")
        self.status("delivered", destinatario="20001")
        self.status("delivered", provedor="wamid.audio-diferente")
        with self.assertRaises(PermissionError):
            self.status("delivered", adulterar=True)
        self.assertIsNone(self.entrega.reservar_envio())
        self.status("delivered")
        self.entrega = Entrega(self.arquivo, **self.identidade)
        self.entrega.enfileirar("primeira-mensagem", self.mensagens)
        texto = self.entrega.reservar_envio()
        self.assertEqual(texto.mensagem.opcoes, ("Por voz", "Por texto"))
        self.entrega.aceito(texto.posicao, "wamid.texto-1")
        self.status("delivered")
        self.assertIsNone(self.entrega.reservar_envio())

    def test_entrega_pode_chegar_antes_da_resposta_da_api(self):
        audio = self.entrega.reservar_envio()
        self.status("read")
        self.entrega.aceito(audio.posicao, "wamid.audio-1")
        self.assertEqual(self.entrega.reservar_envio().mensagem.canal, "texto")

    def test_falha_retém_texto_e_sem_reenvio_automatico(self):
        audio = self.entrega.reservar_envio()
        self.entrega.aceito(audio.posicao, "wamid.audio-1")
        self.status("failed")
        self.entrega = Entrega(self.arquivo, **self.identidade)
        self.assertIsNone(self.entrega.reservar_envio())

    def test_envio_sem_resultado_confirmado_nao_e_repetido(self):
        self.entrega.reservar_envio()
        outra_instancia = Entrega(self.arquivo, **self.identidade)
        self.assertIsNone(outra_instancia.reservar_envio())

    def test_nota_da_sessao_com_integridade_e_sem_repeticao(self):
        nia = Atendimento()
        nia.receber("Oi")
        nia.receber("voz")
        nia.receber("confirmar")
        chave = b"t" * 32
        audio = b"nota-ficticia"
        baixar = Mock(return_value=audio)
        def enviar(origem, evento, hash_midia, adulterar=False):
            msg = {"id": evento, "from": origem, "type": "audio",
                   "audio": {"id": "12345", "mime_type": "audio/ogg; codecs=opus", "sha256": hash_midia}}
            valor = dict(messaging_product="whatsapp", metadata={"phone_number_id": "10000"}, messages=[msg])
            corpo = json.dumps(dict(object="whatsapp_business_account", entry=[
                {"changes": [{"field": "messages", "value": valor}]}])).encode()
            assinatura = "sha256=" + hmac.new(chave, corpo, "sha256").hexdigest()
            return self.entrega.receber_audio(corpo + (b" " if adulterar else b""), assinatura,
                evento=evento, chave_meta=chave, atendimento=nia, modelo="teste", baixar_midia=baixar)
        esperado = hashlib.sha256(audio).hexdigest()
        with patch("scripts.v8_atendimento.transcrever", return_value="limpeza") as motor:
            self.assertEqual(enviar("20001", "wamid.a", esperado), [])
            with self.assertRaises(PermissionError):
                enviar("20000", "wamid.a", esperado, adulterar=True)
            baixar.assert_not_called()
            self.assertIn("indisponível", enviar("20000", "wamid.a", "0" * 64)[0].texto)
            motor.assert_not_called()
            self.assertIn("limpeza", enviar("20000", "wamid.b", esperado)[0].texto)
            self.assertEqual(enviar("20000", "wamid.b", esperado), [])
            self.assertEqual(baixar.call_count, 2)
            motor.assert_called_once_with(audio, modelo="teste")

    def test_segundo_audio_aguarda_entrega_do_primeiro_texto(self):
        self.entrega.enfileirar("segunda-pergunta", self.mensagens)
        audio = Mock(side_effect=["wamid.audio-1", "wamid.audio-2"])
        texto = Mock(return_value="wamid.texto-1")
        def despachar():
            return self.entrega.despachar_proximo(enviar_audio=audio, enviar_texto=texto)
        with patch("scripts.v8_entrega.sintetizar", return_value=b"audio-do-teste") as voz:
            self.assertTrue(despachar())
            voz.assert_called_once_with(self.mensagens[0].texto)
            audio.assert_called_once_with("20000", b"audio-do-teste")
            self.assertFalse(despachar())
            self.status("delivered")
            self.assertTrue(despachar())
            texto.assert_called_once_with("20000", self.mensagens[1].texto, self.mensagens[1].opcoes)
            self.status("sent", provedor="wamid.texto-1")
            self.assertFalse(despachar())
            self.status("delivered", provedor="wamid.texto-1")
            self.assertTrue(despachar())
            self.assertEqual(audio.call_count, 2)

    def test_pode_repetir_sintese_local_mas_retem_envio_incerto(self):
        audio = Mock(side_effect=TimeoutError)
        texto = Mock()
        with patch("scripts.v8_entrega.sintetizar", side_effect=[RuntimeError, b"audio"]):
            with self.assertRaises(RuntimeError):
                self.entrega.despachar_proximo(enviar_audio=audio, enviar_texto=texto)
            audio.assert_not_called()
            with self.assertRaises(TimeoutError):
                self.entrega.despachar_proximo(enviar_audio=audio, enviar_texto=texto)
        self.assertIsNone(self.entrega.reservar_envio())
        texto.assert_not_called()
