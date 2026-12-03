import hashlib
import hmac
import json
import os
import tempfile
from datetime import date, datetime, timedelta
from types import SimpleNamespace

os.environ["DB_PATH"] = tempfile.mktemp(suffix=".db")
os.environ["WHATSAPP_APP_SECRET"] = "segredo"
os.environ["WHATSAPP_VERIFY_TOKEN"] = "verifica"
os.environ["DONO_WHATSAPP"] = "5511900000000"
os.environ["PAINEL_SENHA"] = "senha123"

import pytest
from fastapi.testclient import TestClient

from bot import config, db, ia, main, whatsapp



def setup_module():
    db.iniciar()


# ---------------- webhook ----------------

def _assinar(corpo: bytes) -> str:
    return "sha256=" + hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()


def _payload(wamid, texto="oi", tipo="text", de="5511988887777"):
    m = {"from": de, "id": wamid, "type": tipo}
    if tipo == "text":
        m["text"] = {"body": texto}
    return {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": de, "profile": {"name": "Ana"}}], "messages": [m]}}]}]}


@pytest.fixture
def cliente_http(monkeypatch):
    enviados = []

    async def fake_enviar(para, texto):
        enviados.append((para, texto))

    async def fake_lida(_):
        pass

    async def fake_responder(tel, texto, nome=None):
        return f"eco: {texto}"

    monkeypatch.setattr(whatsapp, "enviar_texto", fake_enviar)
    monkeypatch.setattr(whatsapp, "marcar_lida_digitando", fake_lida)
    monkeypatch.setattr(ia, "responder", fake_responder)
    with TestClient(main.app) as c:
        yield c, enviados


def test_verificacao_webhook(cliente_http):
    c, _ = cliente_http
    r = c.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verifica", "hub.challenge": "123"})
    assert r.status_code == 200 and r.text == "123"
    assert c.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"}).status_code == 403


def test_assinatura_invalida(cliente_http):
    c, _ = cliente_http
    corpo = json.dumps(_payload("w0")).encode()
    assert c.post("/webhook", content=corpo, headers={"X-Hub-Signature-256": "sha256=errado"}).status_code == 401


def test_responde_e_nao_duplica(cliente_http):
    c, enviados = cliente_http
    corpo = json.dumps(_payload("w1", "quanto custa?")).encode()
    for _ in range(2):  # Meta reenviando a mesma mensagem
        assert c.post("/webhook", content=corpo, headers={"X-Hub-Signature-256": _assinar(corpo)}).status_code == 200
    assert enviados == [("5511988887777", "eco: quanto custa?")]


def test_audio_pede_texto(cliente_http):
    c, enviados = cliente_http
    corpo = json.dumps(_payload("w2", tipo="audio")).encode()
    c.post("/webhook", content=corpo, headers={"X-Hub-Signature-256": _assinar(corpo)})
    assert enviados[-1][1] == main.MSG_NAO_TEXTO


def test_comando_dono_pausa_e_volta(cliente_http):
    c, enviados = cliente_http
    for i, cmd in enumerate(["#pausar 5511977776666", None, "#voltar 5511977776666"]):
        if cmd:
            corpo = json.dumps(_payload(f"d{i}", cmd, de="5511900000000")).encode()
        else:  # cliente escreve enquanto pausado: IA fica quieta
            corpo = json.dumps(_payload(f"d{i}", "oi?", de="5511977776666")).encode()
        c.post("/webhook", content=corpo, headers={"X-Hub-Signature-256": _assinar(corpo)})
    textos = [t for _, t in enviados]
    assert any("pausada" in t for t in textos) and any("voltou" in t for t in textos)
    assert "eco: oi?" not in textos
    assert not db.esta_pausado("5511977776666")


def test_painel_exige_senha(cliente_http):
    c, _ = cliente_http
    assert c.get("/painel").status_code == 401
    r = c.get("/painel", auth=("dono", "senha123"))
    assert r.status_code == 200 and "Interessados" in r.text


# ---------------- IA com ferramentas (Claude simulado) ----------------

class FakeClaude:
    def __init__(self, roteiro):
        self.roteiro = list(roteiro)
        self.chamadas = []
        self.messages = self

    async def create(self, **kw):
        self.chamadas.append(kw)
        return self.roteiro.pop(0)


def _bloco_texto(t):
    return SimpleNamespace(type="text", text=t, model_dump=lambda: {"type": "text", "text": t})


def _bloco_tool(nome, args, id_="t1"):
    return SimpleNamespace(type="tool_use", name=nome, input=args, id=id_,
                           model_dump=lambda: {"type": "tool_use", "id": id_, "name": nome, "input": args})


@pytest.mark.asyncio
async def test_fluxo_interessado(monkeypatch):
    avisos = []

    async def fake_enviar(para, texto):
        avisos.append((para, texto))

    monkeypatch.setattr(whatsapp, "enviar_texto", fake_enviar)
    fake = FakeClaude([
        SimpleNamespace(stop_reason="tool_use", content=[
            _bloco_tool("registrar_interessado", {"nome": "Ana Souza", "objetivo": "emagrecer",
                                                  "plano": "3x por semana anual", "periodo": "manhã 6h",
                                                  "resumo_para_professor": "Quer voltar a usar as roupas antigas; parou na academia por falta de orientação."})]),
        SimpleNamespace(stop_reason="end_turn", content=[_bloco_texto("Perfeito, Ana! O professor já vai te chamar 💪")]),
    ])
    monkeypatch.setattr(ia, "_cliente", fake)

    resp = await ia.responder("5511955554444", "quero começar", "Ana Souza")
    assert resp.startswith("Perfeito")
    ultimo = fake.chamadas[1]["messages"][-1]["content"][0]
    assert ultimo["type"] == "tool_result" and "Registrado" in ultimo["content"]
    lead = db.listar("interessados")[0]
    assert lead["nome"] == "Ana Souza" and "emagrecer" in lead["observacao"]
    assert avisos and avisos[0][0] == "5511900000000" and "Ana Souza" in avisos[0][1]
    assert "falta de orientação" in avisos[0][1] and "falta de orientação" in lead["observacao"]
    sistema = fake.chamadas[0]["system"]
    assert "perfil do WhatsApp = Ana Souza" in sistema
    assert "R$ 250" in sistema and "Mezzalira" in sistema and "Next Fit" in sistema
    assert {t["name"] for t in fake.chamadas[0]["tools"]} == {"registrar_interessado", "chamar_atendente"}


@pytest.mark.asyncio
async def test_chamar_atendente_pausa(monkeypatch):
    async def fake_enviar(para, texto):
        pass
    monkeypatch.setattr(whatsapp, "enviar_texto", fake_enviar)
    await ia.executar_ferramenta("chamar_atendente", {"motivo": "quer desconto"}, "5511944443333")
    assert db.esta_pausado("5511944443333")


def test_historico_alterna_papeis():
    tel = "5511933332222"
    db.salvar_mensagem(tel, "assistant", "msg solta")
    db.salvar_mensagem(tel, "user", "a")
    db.salvar_mensagem(tel, "user", "b")
    db.salvar_mensagem(tel, "assistant", "c")
    h = db.historico(tel, 20)
    assert [m["role"] for m in h] == ["user", "assistant"] and h[0]["content"] == "a\nb"


def test_eco_do_app_pausa_cliente(cliente_http):
    c, _ = cliente_http
    payload = {"entry": [{"changes": [{"field": "smb_message_echoes", "value": {
        "message_echoes": [{"from": "5511995814886", "to": "5511922221111", "id": "e1",
                            "type": "text", "text": {"body": "Oi, aqui é o Lucas!"}}]}}]}]}
    corpo = json.dumps(payload).encode()
    assert c.post("/webhook", content=corpo, headers={"X-Hub-Signature-256": _assinar(corpo)}).status_code == 200
    assert db.esta_pausado("5511922221111")


def test_painel_retoma_cliente(cliente_http):
    c, _ = cliente_http
    db.pausar("5511911110000", 5)
    r = c.post("/painel/voltar/5511911110000", auth=("dono", "senha123"), follow_redirects=False)
    assert r.status_code == 303 and not db.esta_pausado("5511911110000")


def test_modo_360dialog_exige_token(monkeypatch, cliente_http):
    c, enviados = cliente_http
    monkeypatch.setattr(config, "PROVEDOR", "360dialog")
    monkeypatch.setattr(config, "WEBHOOK_TOKEN", "tok")
    corpo = json.dumps(_payload("x1", "oi")).encode()
    assert c.post("/webhook", content=corpo).status_code == 401
    assert c.post("/webhook", content=corpo, headers={"X-Webhook-Token": "tok"}).status_code == 200
    assert enviados[-1] == ("5511988887777", "eco: oi")
    assert whatsapp._url().startswith("https://waba-v2.360dialog.io") and "D360-API-KEY" in whatsapp._headers()


@pytest.mark.asyncio
async def test_alerta_saldo(monkeypatch):
    avisos = []
    async def fake_enviar(para, texto):
        avisos.append(texto)
    monkeypatch.setattr(whatsapp, "enviar_texto", fake_enviar)
    db.definir_estado("saldo_base", "1.5")
    db.definir_estado("saldo_desde", "0")
    db.definir_estado("alerta_enviado", "0")
    import time as _t
    db.definir_estado("saldo_desde", str(_t.time()))
    r = SimpleNamespace(usage=SimpleNamespace(input_tokens=200_000, output_tokens=10_000,
                                              cache_creation_input_tokens=0, cache_read_input_tokens=0))
    await ia._contabilizar(r)   # 0.4 + 0.1 = 0.5 -> saldo 1.0 -> alerta
    await ia._contabilizar(r)   # não repete
    assert len(avisos) == 1 and "acabando" in avisos[0]


@pytest.mark.asyncio
async def test_instagram_responde_e_avisa(monkeypatch):
    from bot import instagram
    monkeypatch.setattr(config, "INSTAGRAM_TOKEN", "t")
    monkeypatch.setattr(config, "INSTAGRAM_ID", "1")
    from datetime import datetime, timezone
    agora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
    async def fake_get(caminho, **p):
        if caminho == "1/media":
            return {"data": [{"id": "m1", "caption": "treino", "timestamp": agora}]}
        return {"data": [
            {"id": "c1", "text": "Quanto custa?", "username": "ana"},
            {"id": "c2", "text": "Péssimo atendimento", "username": "bia"},
            {"id": "c3", "text": "top", "username": "personal_lucas_sanguino"},
            {"id": "c4", "text": "lindo", "username": "caio", "replies": {"data": [{"username": "personal_lucas_sanguino"}]}}]}
    postados, avisos = [], []
    async def fake_post(caminho, **d):
        postados.append((caminho, d["message"]))
    async def fake_dec(texto, autor, leg):
        return {"acao": "responder", "resposta": "Chama no WhatsApp!"} if "custa" in texto else {"acao": "avisar_dono", "motivo": "crítica"}
    async def fake_enviar(para, texto):
        avisos.append(texto)
    monkeypatch.setattr(instagram, "_get", fake_get)
    monkeypatch.setattr(instagram, "_post", fake_post)
    monkeypatch.setattr(instagram, "_decidir", fake_dec)
    monkeypatch.setattr(whatsapp, "enviar_texto", fake_enviar)
    await instagram.verificar_comentarios()
    await instagram.verificar_comentarios()   # não repete
    assert postados == [("c1/replies", "Chama no WhatsApp!")]
    assert len(avisos) == 1 and "bia" in avisos[0]
