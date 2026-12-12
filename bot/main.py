"""Servidor web: recebe o webhook do WhatsApp e responde com a IA."""
import asyncio
import html
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import os
import time
from collections import deque
import httpx

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from . import config, db, ia, instagram, totem, whatsapp

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")
logging.getLogger("httpx").setLevel(logging.WARNING)  # não gravar URLs com token nos logs

@asynccontextmanager
async def _ciclo(_app):
    db.iniciar()
    log.info("Bot iniciado. Modelo: %s", config.MODELO)
    tarefa = asyncio.create_task(instagram.ciclo())
    yield
    tarefa.cancel()


app = FastAPI(title="Atendente do estúdio", lifespan=_ciclo)
_travas: dict[str, asyncio.Lock] = {}

MSG_NAO_TEXTO = ("Por enquanto eu só consigo ler mensagens de texto 🙏 "
                 "Pode me escrever o que precisa?")


@app.get("/privacidade", response_class=HTMLResponse)
def privacidade():
    nome = html.escape(config.ESTUDIO.get("nome_estudio", ""))
    end = html.escape(config.ESTUDIO.get("endereco", ""))
    return f"""<!doctype html><html lang="pt-br"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Política de Privacidade</title>
<style>body{{font-family:system-ui;max-width:720px;margin:24px auto;padding:0 16px;line-height:1.5;color:#222}}</style>
<h1>Política de Privacidade — {nome}</h1>
<p>Esta política explica como o {nome} ({end}) trata os dados de quem conversa com a nossa
assistente virtual no WhatsApp.</p>
<h2>Quais dados coletamos</h2>
<p>Número de WhatsApp, nome do perfil, o conteúdo das mensagens enviadas e as informações que
você nos passa na conversa (como objetivo de treino e horário de preferência).</p>
<h2>Para que usamos</h2>
<p>Somente para responder suas dúvidas, combinar aulas e entrar em contato sobre os planos do
estúdio. As respostas são geradas por inteligência artificial (Anthropic Claude), que processa
o texto das mensagens para responder. Não vendemos nem compartilhamos seus dados para outros fins.</p>
<h2>Por quanto tempo guardamos</h2>
<p>O histórico da conversa é usado apenas no atendimento e apagado periodicamente.</p>
<h2>Seus direitos (LGPD)</h2>
<p>Você pode pedir acesso, correção ou exclusão dos seus dados a qualquer momento, pelo próprio
WhatsApp do estúdio ou pessoalmente no endereço acima.</p>
</html>"""


@app.get("/")
def saude():
    return {"ok": True, "estudio": config.ESTUDIO.get("nome_estudio")}


# ------------------------------ Totem do tablet ------------------------------
_tokens_ip = {}


@app.get("/totem/api/gemini-token")
async def gemini_token(request: Request):
    # Render appends the actual client address to X-Forwarded-For.
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "unknown")).split(",")[-1].strip()
    now_mono = time.monotonic()
    for key, events in list(_tokens_ip.items()):
        while events and events[0] <= now_mono - 3600:
            events.popleft()
        if not events:
            del _tokens_ip[key]
    events = _tokens_ip.setdefault(ip, deque())
    if len(events) >= 30:
        raise HTTPException(429, "Limite de sessões atingido")
    events.append(now_mono)
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise HTTPException(503, "Voz indisponível")
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=5)
    setup = {
        "model": "models/gemini-4-live",
        "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}},
        "systemInstruction": {"parts": [{"text": ia.prompt_sistema(None) + totem.VOZ_REGRAS + "\nVocê está no totem dentro do estúdio, fale como numa conversa presencial."}]},
        "inputAudioTranscription": {}, "outputAudioTranscription": {},
    }
    body = {"uses": 1, "expireTime": expires.isoformat(), "newSessionExpireTime": (now + timedelta(minutes=1)).isoformat(), "bidiGenerateContentSetup": setup}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post("https://generativelanguage.googleapis.com/v1beta/auth_tokens", headers={"x-goog-api-key": key}, json=body)
            response.raise_for_status()
            token = response.json()["name"]
    except (httpx.HTTPError, KeyError, ValueError):
        log.warning("Falha ao criar token Gemini")
        raise HTTPException(502, "Voz indisponível")
    from fastapi.responses import JSONResponse
    return JSONResponse({"token": token, "model": setup["model"], "setup": setup, "expires_at": expires.isoformat()}, headers={"Cache-Control": "no-store"})


def _totem_ok(k: str = Query("")):
    if not totem.TOTEM_TOKEN or not secrets.compare_digest(k, totem.TOTEM_TOKEN):
        raise HTTPException(404)


@app.get("/totem", response_class=HTMLResponse)
def totem_pagina():
    return (config.RAIZ / "bot" / "totem.html").read_text(encoding="utf-8")


@app.get("/totem/api/inicio")
async def totem_inicio():
    agenda, erro = [], None
    if totem.nextfit_ativo():
        try:
            agenda = await totem.agenda_dia()
        except Exception as e:
            log.warning("totem agenda: %s", type(e).__name__)
            erro = "agenda indisponível"
    produtos = config.ESTUDIO.get("produtos") or totem.PRODUTOS_PADRAO
    return {"estudio": config.ESTUDIO.get("nome_estudio"), "agenda": agenda, "erro": erro,
            "nextfit": totem.nextfit_ativo(), "link_app": totem.NEXTFIT_LINK_APP,
            "planos": totem.PLANOS, "produtos": produtos, "pix": bool(totem.PIX_CHAVE)}


@app.get("/totem/api/aluno", dependencies=[Depends(_totem_ok)])
async def totem_aluno(cpf: str = Query("")):
    if not totem.nextfit_ativo():
        raise HTTPException(503, "Next Fit não conectado")
    try:
        a = await totem.aluno_por_cpf(cpf)
    except Exception as e:
        log.warning("totem aluno: %s", type(e).__name__)
        raise HTTPException(502, "Next Fit fora do ar")
    if not a:
        raise HTTPException(404, "CPF não encontrado")
    return a


@app.get("/totem/voz", response_class=HTMLResponse)
def totem_voz():
    return (config.RAIZ / "bot" / "totem_voz.html").read_text(encoding="utf-8")


@app.post("/totem/api/conversa")
async def totem_conversa(request: Request):
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "")).split(",")[0].strip()
    if not totem.limite_ok(ip):
        raise HTTPException(429, "Muitas mensagens, espere um pouco")
    dados = await request.json()
    try:
        texto = await totem.conversar(dados.get("historico") or [])
    except Exception as e:
        log.warning("totem voz: %s", type(e).__name__)
        raise HTTPException(502, "Lara indisponível")
    return {"texto": texto}


@app.get("/totem/api/pix")
def totem_pix(valor: float = Query(..., gt=0, le=10000), descricao: str = Query("")):
    try:
        return {"codigo": totem.pix_copia_e_cola(valor, descricao), "valor": valor}
    except ValueError:
        raise HTTPException(503, "Chave Pix não configurada")


# ------------------------------ Webhook ------------------------------

@app.get("/webhook")
def verificar(
    modo: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    desafio: str = Query("", alias="hub.challenge"),
):
    if modo == "subscribe" and config.WHATSAPP_VERIFY_TOKEN and token == config.WHATSAPP_VERIFY_TOKEN:
        return PlainTextResponse(desafio)
    raise HTTPException(403, "token inválido")


@app.post("/webhook")
async def receber(request: Request, tarefas: BackgroundTasks):
    corpo = await request.body()
    if not whatsapp.webhook_autorizado(corpo, request.headers):
        raise HTTPException(401, "não autorizado")
    payload = await request.json()
    # Você respondeu um cliente pelo app no celular: a Lara fica quieta com ele.
    for cliente in whatsapp.extrair_ecos(payload):
        db.pausar(cliente, float(config.ESTUDIO.get("pausa_atendimento_horas", 12)))
    for msg in whatsapp.extrair_mensagens(payload):
        if msg["id"] and db.marcar_processada(msg["id"]):
            tarefas.add_task(processar, msg)
    return {"ok": True}  # responde rápido; a Meta reenvia se demorar


async def processar(msg: dict):
    tel = msg["de"]
    trava = _travas.setdefault(tel, asyncio.Lock())
    async with trava:  # uma resposta por vez para cada cliente
        try:
            if tel == config.DONO_WHATSAPP and (msg["texto"] or "").startswith("#"):
                await comando_dono(msg["texto"])
                return
            if db.esta_pausado(tel):
                db.salvar_mensagem(tel, "user", msg["texto"] or f"[{msg['tipo']}]")
                return
            if msg["nome"]:
                db.salvar_nome(tel, msg["nome"])
            if not msg["texto"]:
                await whatsapp.enviar_texto(tel, MSG_NAO_TEXTO)
                return
            await whatsapp.marcar_lida_digitando(msg["id"])
            resposta = await ia.responder(tel, msg["texto"], msg["nome"])
            await whatsapp.enviar_texto(tel, resposta)
        except Exception:
            log.exception("Falha ao processar mensagem de %s", tel)


async def comando_dono(texto: str):
    """Comandos que o dono manda do próprio WhatsApp para o número do bot:
    #pausar 5511999998888   -> a IA para de responder esse cliente
    #voltar 5511999998888   -> a IA volta a responder
    """
    partes = texto.split()
    cmd = partes[0].lower()
    alvo = "".join(c for c in (partes[1] if len(partes) > 1 else "") if c.isdigit())
    if cmd == "#pausar" and alvo:
        db.pausar(alvo, float(config.ESTUDIO.get("pausa_atendimento_horas", 12)))
        await whatsapp.enviar_texto(config.DONO_WHATSAPP, f"⏸️ IA pausada para {alvo}.")
    elif cmd == "#voltar" and alvo:
        db.pausar(alvo, 0)
        await whatsapp.enviar_texto(config.DONO_WHATSAPP, f"▶️ IA voltou a atender {alvo}.")
    else:
        await whatsapp.enviar_texto(
            config.DONO_WHATSAPP,
            "Comandos: #pausar 55DDDNUMERO  |  #voltar 55DDDNUMERO",
        )


# ------------------------------ Painel ------------------------------

_basic = HTTPBasic()


def _autenticar(cred: HTTPBasicCredentials = Depends(_basic)):
    if not config.PAINEL_SENHA or not secrets.compare_digest(cred.password, config.PAINEL_SENHA):
        raise HTTPException(401, "senha incorreta", headers={"WWW-Authenticate": "Basic"})


def _tabela(titulo: str, linhas: list[dict], colunas: list[str]) -> str:
    def fmt(c, v):
        if c in ("criado_em", "pausado_ate") and v:
            return datetime.fromtimestamp(v, ia.fuso()).strftime("%d/%m %H:%M")
        if c == "telefone" and v:
            return f'<a href="https://wa.me/{v}">{v}</a>'
        return html.escape(str(v or ""))
    cab = "".join(f"<th>{c}</th>" for c in colunas)
    corpo = "".join("<tr>" + "".join(f"<td>{fmt(c, l.get(c))}</td>" for c in colunas) + "</tr>"
                    for l in linhas) or f'<tr><td colspan="{len(colunas)}">Nada ainda</td></tr>'
    return f"<h2>{titulo}</h2><table><tr>{cab}</tr>{corpo}</table>"


@app.get("/painel", response_class=HTMLResponse, dependencies=[Depends(_autenticar)])
def painel():
    return f"""<!doctype html><html lang="pt-br"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Painel</title>
<style>body{{font-family:system-ui;margin:16px;color:#222}}table{{border-collapse:collapse;width:100%;font-size:14px}}
td,th{{border-bottom:1px solid #ddd;padding:6px;text-align:left}}h2{{margin-top:28px}}</style>
<h1>{html.escape(config.ESTUDIO.get('nome_estudio', ''))}</h1>
{_tabela("Interessados em matrícula", db.listar("interessados"), ["criado_em", "nome", "plano", "observacao", "telefone"])}
{_tabela("Pediram atendente", db.listar("chamados"), ["criado_em", "motivo", "telefone"])}
<h2>Instagram</h2>
<form method="post" action="/painel/relatorio"><button>Gerar relatório da semana agora</button></form>
<pre style="white-space:pre-wrap">{html.escape(db.estado("ig_ultimo_relatorio", "") or "")}</pre>
{_tabela("Comentários tratados pela IA", db.listar("comentarios", 50), ["criado_em", "autor", "texto", "acao", "resposta"])}
<h2>Gastos da IA</h2>
<p>Gasto estimado total: <b>US$ {db.gasto_total():.4f}</b> · Saldo estimado: <b>US$ {ia.saldo_estimado():.2f}</b>
(aviso no WhatsApp quando chegar a US$ {config.ALERTA_SALDO_USD:.2f})</p>
<form method="post" action="/painel/saldo">Saldo atual no console (US$): <input name="saldo" size="6">
<button>Atualizar saldo</button></form>
<h2>Lara pausada para</h2>
<p>Quando você responde um cliente pelo app, a Lara fica quieta com ele por algumas horas.</p>
<table><tr><th>telefone</th><th>nome</th><th>até</th><th></th></tr>
{"".join(f'<tr><td><a href="https://wa.me/{p["telefone"]}">{p["telefone"]}</a></td><td>{html.escape(p.get("nome") or "")}</td>'
         f'<td>{datetime.fromtimestamp(p["pausado_ate"], ia.fuso()).strftime("%d/%m %H:%M")}</td>'
         f'<td><form method="post" action="/painel/voltar/{p["telefone"]}"><button>Lara volta a responder</button></form></td></tr>'
         for p in db.pausados()) or '<tr><td colspan="4">Ninguém</td></tr>'}
</table>
</html>"""


@app.post("/painel/relatorio", dependencies=[Depends(_autenticar)])
async def painel_relatorio():
    await instagram.relatorio_semanal()
    return RedirectResponse("/painel", status_code=303)


@app.post("/painel/saldo", dependencies=[Depends(_autenticar)])
async def painel_saldo(request: Request):
    form = await request.body()
    from urllib.parse import parse_qs
    valor = parse_qs(form.decode()).get("saldo", ["0"])[0].replace(",", ".")
    import time as _t
    db.definir_estado("saldo_base", str(float(valor)))
    db.definir_estado("saldo_desde", str(_t.time()))
    db.definir_estado("alerta_enviado", "0")
    return RedirectResponse("/painel", status_code=303)


@app.post("/painel/checkin/{telefone}", dependencies=[Depends(_autenticar)])
def painel_checkin(telefone: str):
    """Lançamento de chegada pelo dono (check-in de hoje)."""
    from . import presenca
    tel = "".join(c for c in telefone if c.isdigit())
    if not tel:
        raise HTTPException(400, "Telefone inválido")
    nova = presenca.registrar(tel, "dono")
    return {"telefone": tel, "registrada": nova}


@app.post("/painel/voltar/{telefone}", dependencies=[Depends(_autenticar)])
def painel_voltar(telefone: str):
    db.pausar("".join(c for c in telefone if c.isdigit()), 0)
    return RedirectResponse("/painel", status_code=303)
