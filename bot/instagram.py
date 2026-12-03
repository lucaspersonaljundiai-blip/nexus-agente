"""Instagram: responde comentários novos e monta o relatório semanal.

Funciona por consulta periódica (a cada INSTAGRAM_INTERVALO_MIN minutos), sem webhook.
"""
import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone

import httpx

from . import config, db, ia, whatsapp

log = logging.getLogger(__name__)
GRAPH = "https://graph.facebook.com/v24.0"


def ativo() -> bool:
    return bool(config.INSTAGRAM_TOKEN and config.INSTAGRAM_ID)


async def _get(caminho: str, **params) -> dict:
    params["access_token"] = config.INSTAGRAM_TOKEN
    async with httpx.AsyncClient(timeout=30) as cli:
        r = await cli.get(f"{GRAPH}/{caminho}", params=params)
        r.raise_for_status()
        return r.json()


async def _post(caminho: str, **dados) -> dict:
    dados["access_token"] = config.INSTAGRAM_TOKEN
    async with httpx.AsyncClient(timeout=30) as cli:
        r = await cli.post(f"{GRAPH}/{caminho}", data=dados)
        r.raise_for_status()
        return r.json()


PROMPT_COMENTARIO = """Você responde comentários no Instagram do {estudio} (@{usuario}), um estúdio de musculação com treino 100% acompanhado pelo professor Lucas, em Jundiaí.

Decida UMA ação para o comentário e responda SOMENTE um JSON:
{{"acao": "responder" | "ignorar" | "avisar_dono", "resposta": "texto ou vazio", "motivo": "curto"}}

Regras:
- "responder": elogios, emojis positivos, marcações de amigos, perguntas sobre treino, preço, horário, local. Resposta curta (1-2 frases), simpática, em português do Brasil, com no máximo 1 emoji, falando como o estúdio. Se a pessoa mostrar interesse (preço, horário, como funciona, quer começar), responda de forma útil e convide para chamar no WhatsApp pelo link da bio para agendar a aula experimental grátis. Não informe preços nos comentários.
- "ignorar": spam, propaganda de terceiros, comentários sem sentido.
- "avisar_dono": reclamação, crítica, assunto sensível, dúvida de saúde específica, ou qualquer coisa em que você não tenha certeza.
- Nunca invente informação. Nunca discuta. Nunca prometa resultado.

Informações do estúdio:
{info}
"""


async def _decidir(texto: str, autor: str, legenda: str) -> dict:
    e = config.ESTUDIO
    sistema = PROMPT_COMENTARIO.format(
        estudio=e.get("nome_estudio", ""), usuario=config.INSTAGRAM_USUARIO,
        info=f"{e.get('sobre', '')}\nHorários: {e.get('funcionamento', '')}\nEndereço: {e.get('endereco', '')}",
    )
    r = await ia.cliente().messages.create(
        model=config.MODELO, max_tokens=300, system=sistema,
        messages=[{"role": "user", "content":
                   f"Legenda do post: {legenda[:500]}\n\nComentário de @{autor}: {texto}"}],
    )
    await ia._contabilizar(r)
    bruto = "".join(b.text for b in r.content if b.type == "text").strip()
    bruto = bruto[bruto.find("{"): bruto.rfind("}") + 1]
    return json.loads(bruto)


async def verificar_comentarios():
    """Busca comentários dos posts recentes e trata os que ainda não foram vistos."""
    midias = await _get(f"{config.INSTAGRAM_ID}/media", fields="id,caption,timestamp", limit=10)
    limite = datetime.now(timezone.utc) - timedelta(days=config.INSTAGRAM_DIAS_COMENTARIOS)
    for m in midias.get("data", []):
        quando = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if quando < limite:
            continue
        coments = await _get(f"{m['id']}/comments", fields="id,text,username,timestamp,replies{username}", limit=50)
        for c in coments.get("data", []):
            if c.get("username") == config.INSTAGRAM_USUARIO:
                continue
            ja_respondido = any(rp.get("username") == config.INSTAGRAM_USUARIO
                                for rp in (c.get("replies") or {}).get("data", []))
            if ja_respondido or not db.marcar_processada("ig:" + c["id"]):
                continue
            try:
                d = await _decidir(c.get("text", ""), c.get("username", ""), m.get("caption") or "")
            except Exception:
                log.exception("Falha ao decidir comentário %s", c["id"])
                continue
            acao = d.get("acao")
            log.info("comentario @%s: %s -> %s", c.get("username"), c.get("text"), acao)
            db.registrar("comentarios", comentario_id=c["id"], autor=c.get("username"),
                         texto=c.get("text"), acao=acao, resposta=d.get("resposta"))
            if acao == "responder" and d.get("resposta"):
                await _post(f"{c['id']}/replies", message=d["resposta"])
            elif acao == "avisar_dono" and config.DONO_WHATSAPP:
                await whatsapp.enviar_texto(
                    config.DONO_WHATSAPP,
                    f"📸 Comentário no Instagram pede sua atenção:\n@{c.get('username')}: {c.get('text')}\n"
                    f"Motivo: {d.get('motivo', '')}")


async def relatorio_semanal() -> str:
    """Resumo dos posts dos últimos 7 dias, comparado com os 7 anteriores."""
    midias = await _get(
        f"{config.INSTAGRAM_ID}/media", limit=40,
        fields="caption,media_product_type,timestamp,like_count,comments_count,"
               "insights.metric(reach,saved,shares)")
    agora = datetime.now(timezone.utc)
    semana, anterior = [], []
    for m in midias.get("data", []):
        t = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        ins = {d["name"]: d["values"][0]["value"] for d in (m.get("insights") or {}).get("data", [])}
        item = {"legenda": (m.get("caption") or "").replace("\n", " ")[:60], "tipo": m.get("media_product_type"),
                "alcance": ins.get("reach", 0), "salvos": ins.get("saved", 0),
                "compart": ins.get("shares", 0), "curtidas": m.get("like_count", 0),
                "coment": m.get("comments_count", 0)}
        if t >= agora - timedelta(days=7):
            semana.append(item)
        elif t >= agora - timedelta(days=14):
            anterior.append(item)
    perfil = await _get(config.INSTAGRAM_ID, fields="followers_count")
    seg = perfil.get("followers_count", 0)
    seg_antes = int(db.estado("ig_seguidores", str(seg)))
    db.definir_estado("ig_seguidores", str(seg))

    def soma(lista, k):
        return sum(i[k] for i in lista)

    linhas = [f"📊 Relatório semanal do Instagram ({agora:%d/%m})",
              f"Seguidores: {seg} ({seg - seg_antes:+d} na semana)",
              f"Posts na semana: {len(semana)} (semana anterior: {len(anterior)})",
              f"Alcance total: {soma(semana, 'alcance')} (anterior: {soma(anterior, 'alcance')})",
              f"Salvos: {soma(semana, 'salvos')} · Compartilhamentos: {soma(semana, 'compart')} · "
              f"Comentários: {soma(semana, 'coment')}"]
    if semana:
        melhor = max(semana, key=lambda i: i["alcance"])
        linhas.append(f"🏆 Melhor post: \"{melhor['legenda']}\" — {melhor['alcance']} de alcance")
    resp = db.listar("comentarios", 500)
    desde = (agora - timedelta(days=7)).timestamp()
    da_semana = [c for c in resp if c["criado_em"] >= desde]
    linhas.append(f"💬 Comentários tratados pela IA: {len(da_semana)} "
                  f"({sum(1 for c in da_semana if c['acao'] == 'responder')} respondidos)")
    texto = "\n".join(linhas)
    db.definir_estado("ig_ultimo_relatorio", texto)
    return texto


async def ciclo():
    """Loop em segundo plano: comentários a cada X minutos; relatório às segundas 8h."""
    if not ativo():
        log.info("Instagram não configurado.")
        return
    while True:
        try:
            await verificar_comentarios()
            agora = datetime.now(ia.fuso())
            chave = agora.strftime("%G-%V")
            if agora.weekday() == 0 and agora.hour >= 8 and db.estado("ig_relatorio_semana") != chave:
                texto = await relatorio_semanal()
                db.definir_estado("ig_relatorio_semana", chave)
                if config.DONO_WHATSAPP:
                    await whatsapp.enviar_texto(config.DONO_WHATSAPP, texto)
        except Exception:
            log.exception("Erro no ciclo do Instagram")
        await asyncio.sleep(config.INSTAGRAM_INTERVALO_MIN * 60)
