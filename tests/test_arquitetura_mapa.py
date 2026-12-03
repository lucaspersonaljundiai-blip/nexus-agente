import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import arquitetura_mapa as am  # noqa: E402


class ArquiteturaMapaTest(unittest.TestCase):
    def setUp(self):
        self.arq = am.load()

    def test_arquivo_real_e_valido_e_bate_com_o_codigo(self):
        self.assertEqual(am.check(self.arq), [])

    def test_nia_e_unica_e_integracoes_orbitam_ela(self):
        nia = [n for n in self.arq["nos"] if n["id"] == "nia"]
        self.assertEqual(len(nia), 1)
        for i in ("whatsapp", "calendar", "postgres", "render", "github", "anthropic"):
            self.assertEqual(next(n for n in self.arq["nos"] if n["id"] == i)["orbita"], "nia")

    def test_anthropic_planejada_nao_esta_ligada_no_codigo(self):
        no = next(n for n in self.arq["nos"] if n["id"] == "anthropic")
        self.assertEqual(no["estado"], "planejada")

    def test_check_acusa_mapa_que_mente_sobre_integracao(self):
        arq = am.apply(self.arq, {"operacoes": [{"op": "set_estado", "id": "anthropic", "valor": "no ar"}]})
        self.assertTrue(any("código não o usa" in e for e in am.check(arq)))

    def test_check_acusa_codigo_que_usa_integracao_planejada(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "scripts").mkdir()
            (Path(d) / "scripts" / "x.py").write_text('URL = "https://api.anthropic.com/v1"\n')
            self.assertTrue(any("ligado no código" in e for e in am.check(self.arq, d)))

    def test_apply_aceita_mudanca_valida_sem_alterar_o_original(self):
        pedido = {"operacoes": [{"op": "add_no", "id": "sms", "rotulo": "SMS", "grupo": "atend", "orbita": "nia"},
                                {"op": "add_ligacao", "de": "nia", "para": "sms", "relacao": "avisa por"}]}
        novo = am.apply(self.arq, pedido)
        self.assertIn("sms", [n["id"] for n in novo["nos"]])
        self.assertNotIn("sms", [n["id"] for n in self.arq["nos"]])

    def test_apply_recusa_operacao_desconhecida_e_estrutura_quebrada(self):
        with self.assertRaises(ValueError):
            am.apply(self.arq, {"operacoes": [{"op": "rodar_comando", "valor": "rm -rf /"}]})
        with self.assertRaises(ValueError):
            am.apply(self.arq, {"operacoes": [{"op": "set_orbita", "id": "worker", "valor": "nao_existe"}]})
        with self.assertRaises(ValueError):
            am.apply(self.arq, {"operacoes": [{"op": "set_orbita", "id": "worker", "valor": "worker"}]})


if __name__ == "__main__":
    unittest.main()
