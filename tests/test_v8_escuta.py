import os
import subprocess
from threading import Event, Thread
import unittest
from unittest.mock import patch

from scripts.v8_atendimento import Atendimento
from scripts.v8_escuta import AudioIncompreensivel, EscutaIndisponivel, _conciliar_leituras, _texto_reconhecido
from scripts.v8_voz import sintetizar


def reconhecimento(texto, tokens):
    return {"model": {"multilingual": True}, "params": {"translate": False},
            "result": {"language": "pt"}, "transcription": [{"text": texto, "tokens": tokens}]}


class Escuta(unittest.TestCase):
    def setUp(self):
        self.nia = Atendimento()
        self.nia.receber("Oi")
        self.nia.receber("voz")
        self.nia.receber("confirmar")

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
        self.nia.receber("confirmar")
        self.nia.receber("Retorno")
        self.nia.receber("confirmar")
        with patch("scripts.v8_atendimento.transcrever", return_value="Eu não vou levar exames.") as motor:
            saida = self.ouvir("1")
            self.assertEqual(self.ouvir("1"), [])
            motor.assert_called_once()
        self.assertNotIn("exams", self.nia.respostas)
        self.nia.receber("confirmar")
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

    def test_troca_e_confirma_por_audio_apos_toque(self):
        saida = self.nia.receber("Limpeza")
        self.assertEqual(saida[0].texto, "Você escolheu limpeza. Diga confirmar ou trocar.")
        self.assertEqual(saida[1].opcoes, ("Confirmar", "Trocar"))
        with patch("scripts.v8_atendimento.transcrever", side_effect=[
                "Não, talvez", "Trocar", "Quero uma avaliação", "Confirmar"]):
            self.assertEqual(self.ouvir("incerto")[1].opcoes, ("Confirmar", "Trocar"))
            self.assertEqual(self.ouvir("troca")[1].opcoes, ("Avaliação", "Limpeza", "Revisão"))
            self.assertFalse(self.nia.respostas)
            self.assertIn("avaliação", self.ouvir("nova")[0].texto)
            self.assertFalse(self.nia.respostas)
            self.assertEqual(self.ouvir("aceite")[1].opcoes, ("Primeira consulta", "Retorno"))
            self.assertEqual(self.ouvir("aceite"), [])
        self.assertEqual(self.nia.respostas, {"motive": "Avaliação"})

    def test_releitura_precisa_preservar_a_frase_inteira(self):
        a = reconhecimento("Eu quero limpeza", [{"text": t, "p": p}
                           for t, p in [(" Eu", 0.46), (" quero", 0.8), (" limpeza", 0.96)]])
        b = reconhecimento("Não quero limpeza", [{"text": t, "p": p}
                           for t, p in [(" Não", 0.46), (" quero", 0.8), (" limpeza", 0.96)]])
        self.assertEqual(_conciliar_leituras(a, a), "Eu quero limpeza")
        with self.assertRaises(AudioIncompreensivel):
            _conciliar_leituras(a, b)
        with self.assertRaises(AudioIncompreensivel):
            _conciliar_leituras(b, b)

    @unittest.skipUnless(os.environ.get("NEXUS_V8_MODELO_WHISPER"), "requer modelo local em português")
    def test_reconhece_audio_ogg_sintetico_em_portugues(self):
        # A voz do paciente da amostra permanece independente da voz da NIA.
        onda = subprocess.run(["espeak-ng", "-v", "pt-br", "-b", "1", "-s", "150", "--stdout", "--stdin"],
                              input=b"Eu quero uma limpeza.", capture_output=True, check=True).stdout
        audio = subprocess.run(["ffmpeg", "-v", "error", "-f", "wav", "-i", "pipe:0", "-ac", "1",
                                "-ar", "48000", "-c:a", "libopus", "-application", "voip", "-b:a", "32k",
                                "-f", "ogg", "pipe:1"], input=onda, capture_output=True, check=True).stdout
        # Diagnóstico restrito a esta amostra sintética. O atendimento não registra falas.
        with patch("scripts.v8_escuta._texto_reconhecido", wraps=_texto_reconhecido) as interpretar:
            saida = self.nia.receber_audio_triagem("amostra", audio, modelo=os.environ["NEXUS_V8_MODELO_WHISPER"])
        detalhe = [chamada.args[0]["transcription"] for chamada in interpretar.call_args_list]
        print(f"Amostra sintética inicial: etapa {self.nia.etapa}.")
        self.assertEqual(self.nia.resposta_pendente, "Limpeza", msg=(saida[0].texto, detalhe))
        self.assertNotIn("motive", self.nia.respostas)
        self.assertEqual(saida[0].texto, "Você escolheu limpeza. Diga confirmar ou trocar.")
        self.assertTrue(sintetizar(saida[0].texto).startswith(b"OggS"))
        self.nia.receber("confirmar")
        self.assertEqual(self.nia.respostas["motive"], "Limpeza")
