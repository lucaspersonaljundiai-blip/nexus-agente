from contextlib import closing
from datetime import datetime, timedelta, timezone
import hmac
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from scripts.v8_whatsapp_ingress import EntradaWhatsApp, WEBHOOK_PATH, aplicacao_teste


class ReceptorV8(unittest.TestCase):
    def setUp(self):
        pasta = self.enterContext(TemporaryDirectory())
        self.banco = Path(pasta) / "v8.sqlite"
        self.inicio = datetime(2028, 3, 21, 15, tzinfo=timezone.utc)
        self.credenciais = dict(sessao="ensaio-v8", conta="12345", linha="67890",
                                 paciente="10000000001", medico="10000000002", chave_meta=b"x" * 32,
                                 inicio=self.inicio, fim=self.inicio + timedelta(minutes=30))
        self.entrada = EntradaWhatsApp(self.banco, **self.credenciais)

    def evento(self, id, *, papel="paciente", texto="Oi", idade=0, contexto=None):
        item = {"id": "wamid." + id, "from": self.credenciais[papel], "type": "text",
                "timestamp": str(int(self.inicio.timestamp()) + idade), "text": {"body": texto}}
        if contexto:
            item["context"] = {"id": "wamid." + contexto}
        return item

    def corpo(self, *mensagens, recibos=(), conta="12345", linha="67890"):
        valor = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": linha},
                 "messages": mensagens, "statuses": recibos}
        corpo = json.dumps({"object": "whatsapp_business_account", "entry": [{"id": conta,
                           "changes": [{"field": "messages", "value": valor}]}]}).encode()
        return corpo, "sha256=" + hmac.digest(self.credenciais["chave_meta"], corpo, "sha256").hex()

    def linhas(self):
        with closing(sqlite3.connect(self.banco)) as db:
            return db.execute("SELECT evento, classe, papel, dados FROM v8_entrada_whatsapp ORDER BY ordem").fetchall()

    def test_deduplica_e_persiste_apenas_papeis_vinculados(self):
        desconhecido = dict(self.evento("outro"), **{"from": "10000000003"})
        medico = self.evento("aceite", papel="medico", texto="Aprovar pedido", contexto="pedido")
        medico_sem_contexto = self.evento("solto", papel="medico", texto="Aprovar pedido")
        recibo = {"id": "wamid.pedido", "recipient_id": self.credenciais["medico"],
                  "status": "delivered", "timestamp": medico["timestamp"]}
        corpo = self.corpo(self.evento("inicio"), desconhecido, medico, medico_sem_contexto,
                           self.evento("antigo", idade=-1), recibos=(recibo,))
        self.assertEqual(self.entrada.receber(*corpo), 3)
        reinicio = EntradaWhatsApp(self.banco, **self.credenciais)
        self.assertEqual(reinicio.receber(*corpo), 0)
        linhas = self.linhas()
        self.assertEqual([linha[:3] for linha in linhas], [
            ("wamid.inicio", "mensagem", "paciente"), ("wamid.aceite", "mensagem", "medico"),
            ("wamid.pedido", "delivered", "medico"),
        ])
        self.assertEqual(json.loads(linhas[1][3])["contexto"], "wamid.pedido")

    def test_rejeita_outro_app_ou_linha_e_corpo_adulterado(self):
        evento = self.evento("inicio")
        corpo, assinatura = self.corpo(evento)
        for dados in (self.corpo(evento, conta="12346"), self.corpo(evento, linha="67891"),
                      (corpo + b" ", assinatura)):
            with self.assertRaises(PermissionError):
                self.entrada.receber(*dados)
        self.assertEqual(self.linhas(), [])

    def test_conflito_de_replay_desfaz_lote_inteiro(self):
        self.entrada.receber(*self.corpo(self.evento("registrado")))
        with self.assertRaises(ValueError):
            self.entrada.receber(*self.corpo(self.evento("novo"), self.evento("registrado", texto="Outro")))
        self.assertEqual([linha[0] for linha in self.linhas()], ["wamid.registrado"])
        with self.assertRaises(ValueError):
            EntradaWhatsApp(self.banco, **dict(self.credenciais, medico="10000000003"))

    def test_http_confirma_desafio_e_ack_apos_commit(self):
        token = "t" * 32
        app = aplicacao_teste(self.entrada, host="teste.example", token_verificacao=token)
        corpo, assinatura = self.corpo(self.evento("inicio"))
        env = {"PATH_INFO": WEBHOOK_PATH, "HTTP_HOST": "teste.example", "wsgi.url_scheme": "https",
               "REQUEST_METHOD": "GET", "QUERY_STRING": urlencode({
                   "hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "42"})}

        def chamada(**alteracoes):
            status = []
            if alteracoes.get("REQUEST_METHOD") == "POST":
                alteracoes["wsgi.input"] = BytesIO(corpo)
            resposta = b"".join(app(dict(env, **alteracoes), lambda s, _: status.append(s)))
            return status[0], resposta

        self.assertEqual(chamada(), ("200 OK", b"42"))
        self.assertEqual(chamada(HTTP_HOST="outra.example")[0], "404 Not Found")
        post = dict(REQUEST_METHOD="POST", QUERY_STRING="", CONTENT_LENGTH=str(len(corpo)),
                    CONTENT_TYPE="application/json", HTTP_X_HUB_SIGNATURE_256=assinatura)
        with patch.object(self.entrada, "receber", side_effect=sqlite3.OperationalError):
            self.assertEqual(chamada(**post), ("503 Service Unavailable", b"NOT_COMMITTED"))
        self.assertEqual(self.linhas(), [])
        self.assertEqual(chamada(**post), ("200 OK", b"EVENT_COMMITTED"))
        self.assertEqual(len(self.linhas()), 1)
