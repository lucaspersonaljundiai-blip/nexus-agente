"""Prévia HTTP do briefing V8 com consulta, relógio e transporte fictícios."""
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
import hmac
import json
import os

from .v8_atendimento import Atendimento, FUSO
from .v8_entrega import Entrega


def ensaiar():
    linha, paciente, medico = "10000", "20000", "30000"
    consulta = datetime(2028, 3, 21, 14, 15, tzinfo=FUSO)
    janela = consulta - timedelta(minutes=10)
    chave = token_bytes(32)
    capturados = []

    def evento(categoria, item):
        dados = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": linha},
                 categoria: [item]}
        corpo = json.dumps({"object": "whatsapp_business_account", "entry": [
            {"changes": [{"field": "messages", "value": dados}]},
        ]}).encode()
        return corpo, "sha256=" + hmac.digest(chave, corpo, "sha256").hex()

    def enviar(destino, texto, opcoes):
        if destino != medico or opcoes:
            raise RuntimeError("Destino inesperado no ensaio")
        capturados.append(texto)
        return "wamid.ensaio-briefing"

    with TemporaryDirectory() as pasta:
        banco = Path(pasta) / "ensaio.sqlite"
        identidade = dict(sessao="paciente-ensaio", linha=linha, destinatario=paciente)
        entrega = Entrega(banco, **identidade)
        nia = Atendimento()
        for resposta in ("Oi", "por texto", "confirmar", "Limpeza", "trocar",
                         "Revisão", "confirmar", "Retorno", "confirmar", "Não", "confirmar"):
            nia.receber(resposta)
        nia.disponibilizar([consulta])
        nia.receber("14:15")
        nia.receber("confirmo")
        pedido = nia.pedido_medico
        revisao = entrega.solicitar_revisao_medica(nia, telefone_medico=medico)
        revisao.despachar_proximo(enviar_audio=None, enviar_texto=lambda *_: "wamid.ensaio-pedido")
        corpo, assinatura = evento("messages", {
            "id": "wamid.ensaio-aprovacao", "from": medico, "type": "interactive",
            "context": {"id": "wamid.ensaio-pedido"},
            "interactive": {"type": "button_reply", "button_reply": {"title": "Aprovar pedido"}},
        })
        entrega.receber_decisao_medica(nia, corpo, assinatura, chave_meta=chave)
        entrega.comunicar_reserva_verificada(nia, consulta)
        entrega = Entrega(banco, **identidade)

        def ciclo(agora):
            return entrega.despachar_briefings(
                relogio=lambda: agora, reserva_vigente=lambda p, h: (p, h) == (pedido, consulta),
                enviar_texto=enviar,
            )

        antes = ciclo(janela - timedelta(seconds=1))
        na_janela = ciclo(janela)
        repeticao = ciclo(janela)
        if (antes, na_janela, repeticao) != (0, 1, 0) or len(capturados) != 1:
            raise RuntimeError("O briefing não respeitou o horário ou a quantidade de envios")

        fila_medico = Entrega(banco, sessao=f"briefing-{pedido}", linha=linha, destinatario=medico)
        corpo, assinatura = evento("statuses", {
            "id": "wamid.ensaio-briefing", "recipient_id": medico, "status": "delivered",
        })
        fila_medico.registrar_webhook(corpo, assinatura, chave_meta=chave)
        with fila_medico.conexao() as db:
            recibo = db.execute(
                "SELECT estado FROM v8_envios WHERE sessao = ? AND evento = ?",
                (fila_medico.sessao, pedido),
            ).fetchone()
        if recibo != ("concluido",):
            raise RuntimeError("O comprovante simulado ficou sem vínculo com o briefing")
    return {"modo": "simulado", "consulta": consulta.isoformat(), "disparo": janela.isoformat(),
            "antes_da_janela": antes, "na_janela": na_janela, "novo_envio_ao_reprocessar": repeticao,
            "comprovante_simulado": "entregue", "briefing": capturados[0]}


@lru_cache(maxsize=1)
def resultado():
    return json.dumps(ensaiar(), ensure_ascii=False, indent=2).encode()


def application(environ, responder):
    if environ.get("REQUEST_METHOD") != "GET":
        status, corpo = "405 Method Not Allowed", b'{"erro":"metodo nao permitido"}'
    elif environ.get("PATH_INFO") in ("/", "/ensaio/briefing"):
        status, corpo = "200 OK", resultado()
    else:
        status, corpo = "404 Not Found", b'{"erro":"rota inexistente"}'
    responder(status, [("Content-Type", "application/json; charset=utf-8"),
                       ("Content-Length", str(len(corpo)))])
    return [corpo]


if __name__ == "__main__":
    from wsgiref.simple_server import make_server

    with make_server("0.0.0.0", int(os.environ.get("PORT", "8000")), application) as servidor:
        servidor.serve_forever()
