import os
from threading import Event, Thread
import unittest
from unittest.mock import patch

from scripts.v8_atendimento import Atendimento
from scripts.v8_escuta import AudioIncompreensivel, EscutaIndisponivel, _texto_reconhecido
from scripts.v8_voz import sintetizar


def reconhecimento(texto, tokens):
    return {"model": {"multilingual": True}, "params": {"translate": False},
            "result": {"language": "pt"}, "transcription": [{"text": texto, "tokens": tokens}]}


class Escuta(unittest.TestCase):
    def setUp(self):
        self.nia = Atendimento()
        self.nia.receber("Oi")
        self.nia.receber("voz")

    def ouvir(self, evento):
        return self.nia.receber_audio_triagem(evento, b"ensaio", modelo="ficticio")

    def test_fala_com_duas_opcoes_pede_repeticao(self):
        with patch("scripts.v8_atendimento.transcrever", return_value="Uma limpeza ou uma revisão."):
            saida = self.ouvir("1")
        self.assertIn("Não entendi", saida[0].texto)
        self.assertEqual(self.nia.etapa, "motive")
        self.assertFalse(self.nia.respostas)

    def test_nega_exames_e_deduplica_o_audio(self):
        self.nia.receber("Avaliação")
        self.nia.receber("Retorno")
        with patch("scripts.v8_atendimento.transcrever", return_value="Eu não vou levar exames.") as motor:
            saida = self.ouvir("1")
            self.assertEqual(self.ouvir("1"), [])
            motor.assert_called_once()
        self.assertEqual(self.nia.respostas["exams"], "Não")
        self.assertIn("não vai trazer exames", saida[0].texto)

    def test_ruido_e_falha_tecnica_recebem_respostas_diferentes(self):
        with patch("scripts.v8_atendimento.transcrever",
                   side_effect=[AudioIncompreensivel(), EscutaIndisponivel()]):
            self.assertIn("Não entendi", self.ouvir("1")[0].texto)
            self.assertIn("indisponível", self.ouvir("2")[0].texto)
        self.assertEqual(self.nia.respostas, {})

    def test_mensagem_de_voz_inicia_conversa(self):
        self.nia = Atendimento()
        with patch("scripts.v8_atendimento.transcrever") as motor:
            saida = self.ouvir("1")
            self.assertEqual(self.ouvir("1"), [])
            motor.assert_not_called()
        self.assertEqual(saida[1].opcoes, ("Por voz", "Por texto"))

    def test_transcricao_lenta_nao_responde_outra_pergunta(self):
        iniciou, liberar = Event(), Event()
        def ouvir_depois(*args, **kwargs):
            iniciou.set()
            liberar.wait(5)
            return "limpeza"
        resultado = []
        with patch("scripts.v8_atendimento.transcrever", side_effect=ouvir_depois):
            trabalho = Thread(target=lambda: resultado.extend(self.ouvir("1")))
            trabalho.start()
            try:
                self.assertTrue(iniciou.wait(5))
                self.nia.receber("Avaliação")
                self.nia.receber("corrigir")
            finally:
                liberar.set()
                trabalho.join(5)
        self.assertFalse(trabalho.is_alive())
        self.assertEqual(resultado, [])
        self.assertEqual(self.nia.respostas, {})

    def test_palavra_negativa_incerta_invalida_frase(self):
        tokens = [{"text": "Não", "p": 0.31}, {"text": " vou", "p": 0.99}]
        with self.assertRaises(AudioIncompreensivel):
            _texto_reconhecido(reconhecimento("Não vou", tokens))
        tokens[0]["p"] = 0.99
        self.assertEqual(_texto_reconhecido(reconhecimento("Não vou", tokens)), "Não vou")

    @unittest.skipUnless(os.environ.get("NEXUS_V8_MODELO_WHISPER"), "requer modelo local em português")
    def test_reconhece_audio_ogg_sintetico_em_portugues(self):
        audio = sintetizar("Eu quero uma limpeza.")
        # Diagnóstico restrito a esta amostra sintética. O atendimento não registra falas.
        with patch("scripts.v8_escuta._texto_reconhecido", wraps=_texto_reconhecido) as interpretar:
            saida = self.nia.receber_audio_triagem("amostra", audio, modelo=os.environ["NEXUS_V8_MODELO_WHISPER"])
        detalhe = [chamada.args[0]["transcription"] for chamada in interpretar.call_args_list]
        print(f"Amostra sintética inicial: {len(detalhe)} leitura(s), etapa {self.nia.etapa}.")
        if self.nia.etapa == "motive":
            self.assertIn("Não entendi", saida[0].texto)
            repeticao = sintetizar("Quero uma limpeza.")
            with patch("scripts.v8_escuta._texto_reconhecido", wraps=_texto_reconhecido) as repetir:
                saida = self.nia.receber_audio_triagem("repeticao", repeticao, modelo=os.environ["NEXUS_V8_MODELO_WHISPER"])
            detalhe.extend(c.args[0]["transcription"] for c in repetir.call_args_list)
        self.assertEqual(self.nia.respostas.get("motive"), "Limpeza", msg=(saida[0].texto, detalhe))
        self.assertIn("limpeza", saida[0].texto)
