import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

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
