import os
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.v8_atendimento import Atendimento, FUSO
from scripts.v8_voz import gravacoes, sintetizar, trechos


class VozV8(unittest.TestCase):
    def test_gravacao_integral_real_e_ausencia_de_modelo(self):
        texto = "Obrigada por procurar nossa clínica. Se precisar de ajuda com seu agendamento, é só chamar por aqui."
        with patch.dict(os.environ, {"NEXUS_V8_MODELO_VOZ": ""}):
            audio = sintetizar(texto)
            self.assertEqual(audio[:4], b"OggS")
            self.assertIn(b"OpusHead", audio[:128])
            with self.assertRaisesRegex(RuntimeError, "fala nova"):
                sintetizar(texto + " Até quarta-feira.")

    def test_trechos_preservam_resumo_completo(self):
        fala = " ".join(["Você escolheu manutenção do aparelho."] * 15) + " O horário é quinze horas e vinte minutos."
        segmentos = list(trechos(fala))
        self.assertEqual(list(trechos("Retorno. Confira o horário.")), ["Retorno. Confira o horário."])
        self.assertEqual(" ".join(segmentos), fala)
        self.assertTrue(all(len(s) <= 160 for s in segmentos))

    def ensaiar(self):
        nia = Atendimento(motivos=["Manutenção do aparelho", "Clareamento"], exames=["Escaneamento digital"])
        for valor in ("Oi", "voz", "confirmar"):
            nia.receber(valor)
        fala = nia.receber("Manutenção do aparelho")[0].texto
        self.assertEqual(fala, "A opção que você escolheu foi manutenção do aparelho. Diga confirmar ou trocar.")
        nia.receber("trocar")
        self.assertNotIn("motive", nia.respostas)
        for evento, frase in enumerate(("Clareamento", "Confirmar", "Retorno", "Confirmar",
                                        "Sim", "Confirmar", "Escaneamento digital", "Confirmar")):
            with patch("scripts.v8_atendimento.transcrever", return_value=frase):
                mensagens = nia.receber_audio_triagem(str(evento), b"nota de teste", modelo="teste")
        self.assertIn(mensagens[0].texto, gravacoes()[0])
        dia = datetime(2028, 3, 21, 14, 15, tzinfo=FUSO)
        nia.disponibilizar([dia])
        resumo = nia.receber("14:15")[0].texto
        for dado in ("Clareamento", "Retorno", "Escaneamento digital", "21 de março de 2028", "14 horas e 15 minutos"):
            self.assertIn(dado, resumo)
        self.assertTrue(resumo.endswith("Para pedir a reserva, diga confirmo. Para mudar os dados, diga corrigir."))
        return fala, resumo

    def test_catalogo_da_clinica_chega_a_confirmacao_e_ao_resumo(self):
        self.ensaiar()

    @unittest.skipUnless(os.environ.get("NEXUS_V8_MODELO_VOZ"), "requer pesos locais da voz")
    def test_modelo_real_com_referencia_da_nia(self):
        for nome, fala in zip(("escolha", "resumo"), self.ensaiar()):
            som = sintetizar(fala)
            self.assertEqual(som[:4], b"OggS")
            self.assertIn(b"OpusHead", som[:128])
            self.assertGreater(len(som), 2000)
            if destino := os.environ.get("NEXUS_V8_AMOSTRAS_TESTE"):
                (Path(destino) / f"NIA_V8_{nome}.ogg").write_bytes(som)
