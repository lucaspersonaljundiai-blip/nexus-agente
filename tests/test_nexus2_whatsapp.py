import json
import unittest
from unittest.mock import Mock

from scripts.nexus2_whatsapp import consultar_whatsapp


class ProntidaoWhatsApp(unittest.TestCase):
    def setUp(self):
        self.env = {
            "NEXUS_META_WABA_ID": "10000000001",
            "NEXUS_META_PHONE_NUMBER_ID": "10000000002",
            "NEXUS_META_ACCESS_TOKEN": "credencial-ficticia-reservada",
            "NEXUS_META_GRAPH_VERSION": "v27.0",
        }
        self.resposta = {
            "id": "10000000002",
            "health_status": {
                "can_send_message": "AVAILABLE",
                "entities": [
                    {"entity_type": tipo, "id": str(10000000000 + numero), "can_send_message": "AVAILABLE"}
                    for tipo, numero in (("WABA", 1), ("PHONE_NUMBER", 2), ("BUSINESS", 3), ("APP", 4))
                ],
            },
        }

    def consultar(self, status=200, corpo=None):
        get = Mock(return_value=(status, json.dumps(self.resposta if corpo is None else corpo).encode()))
        resultado = consultar_whatsapp(self.env, get=get)
        get.assert_called_once_with(
            "https://graph.facebook.com/v27.0/10000000002?fields=health_status",
            self.env["NEXUS_META_ACCESS_TOKEN"],
        )
        self.assertNotIn(self.env["NEXUS_META_ACCESS_TOKEN"], json.dumps(resultado))
        return resultado

    def test_consulta_linha_configurada(self):
        self.assertEqual(self.consultar()["estado"], "AVAILABLE")

    def test_nao_consulta_sem_configuracao(self):
        get = Mock()
        del self.env["NEXUS_META_ACCESS_TOKEN"]
        self.env["NEXUS_META_PHONE_NUMBER_ID"] = "outro/endpoint"
        resultado = consultar_whatsapp(self.env, get=get)
        self.assertEqual(resultado, {
            "estado": "CONFIGURACAO_PENDENTE",
            "ausentes": ["NEXUS_META_ACCESS_TOKEN"],
            "invalidos": ["NEXUS_META_PHONE_NUMBER_ID"],
        })
        get.assert_not_called()

    def test_relata_bloqueio_e_limitacao_sem_identificadores(self):
        entidades = self.resposta["health_status"]["entities"]
        entidades[0].update(can_send_message="BLOCKED", errors=[{
            "error_code": 141006, "error_description": "detalhe privado"
        }])
        entidades[2].update(can_send_message="LIMITED", errors=[{"error_code": 141010}])
        resultado = self.consultar()
        self.assertEqual(resultado["estado"], "BLOCKED")
        self.assertEqual(resultado["entidades"]["WABA"], {"estado": "BLOCKED", "codigos": [141006]})
        self.assertEqual(resultado["entidades"]["BUSINESS"], {"estado": "LIMITED", "codigos": [141010]})
        self.assertNotIn("detalhe privado", json.dumps(resultado))
        self.assertNotIn("10000000001", json.dumps(resultado))

    def test_exige_vinculo_entre_conta_e_linha(self):
        self.resposta["health_status"]["entities"][0]["id"] = "99999999999"
        self.assertEqual(self.consultar(), {"estado": "VINCULO_NAO_CONFIRMADO"})

    def test_resposta_incompleta_nao_declara_prontidao(self):
        self.resposta["health_status"]["entities"].pop()
        self.assertEqual(self.consultar()["estado"], "VINCULO_NAO_CONFIRMADO")

    def test_erro_da_meta_redigido(self):
        self.assertEqual(self.consultar(403, {"error": {
            "code": 131005, "message": self.env["NEXUS_META_ACCESS_TOKEN"]
        }}), {"estado": "ERRO_META", "http_status": 403, "codigo": 131005})

    def test_falha_de_rede_sem_repeticao(self):
        get = Mock(side_effect=TimeoutError("mensagem privada"))
        self.assertEqual(consultar_whatsapp(self.env, get=get), {"estado": "META_INDISPONIVEL"})
        get.assert_called_once()
