"""Envio de mensagens e leitura do webhook da API oficial do WhatsApp (Meta Cloud API)."""
import hashlib
import hmac
import logging

import httpx

from . import config

log = logging.getLogger(__name__)


def webhook_autorizado(corpo: bytes, headers) -> bool:
    """Garante que a chamada veio do WhatsApp (Meta) ou do provedor (360dialog)."""
    if config.WEBHOOK_TOKEN:
        if not hmac.compare_digest(headers.get("X-Webhook-Token", ""), config.WEBHOOK_TOKEN):
            return False
    if config.PROVEDOR == "meta":
        return assinatura_valida(corpo, headers.get("X-Hub-Signature-256"))
    return bool(config.WEBHOOK_TOKEN)  # 360dialog: exige o token


def assinatura_valida(corpo: bytes, cabecalho: str | None) -> bool:
    """Confere o cabeçalho X-Hub-Signature-256 para garantir que a mensagem veio da Meta."""
    if not config.WHATSAPP_APP_SECRET:
        return True  # sem segredo configurado (só para testes locais)
    if not cabecalho or not cabecalho.startswith("sha256="):
        return False
    esperado = hmac.new(config.WHATSAPP_APP_SECRET.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, cabecalho[7:])


def extrair_mensagens(payload: dict) -> list[dict]:
    """Transforma o JSON do webhook numa lista simples de mensagens recebidas."""
    saida = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            valor = change.get("value", {})
            nomes = {
                c.get("wa_id"): c.get("profile", {}).get("name")
                for c in valor.get("contacts", [])
            }
            for m in valor.get("messages", []):
                tipo = m.get("type")
                texto = None
                if tipo == "text":
                    texto = m.get("text", {}).get("body")
                elif tipo == "button":
                    texto = m.get("button", {}).get("text")
                elif tipo == "interactive":
                    i = m.get("interactive", {})
                    texto = (i.get("button_reply") or i.get("list_reply") or {}).get("title")
                saida.append({
                    "id": m.get("id"),
                    "de": m.get("from"),
                    "nome": nomes.get(m.get("from")),
                    "tipo": tipo,
                    "texto": texto,
                })
    return saida


def extrair_ecos(payload: dict) -> list[str]:
    """Números de clientes para quem o DONO respondeu pelo app WhatsApp Business
    (webhook smb_message_echoes, quando o número usa coexistência app + API)."""
    clientes = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "smb_message_echoes":
                continue
            for eco in change.get("value", {}).get("message_echoes", []):
                if eco.get("to"):
                    clientes.append(eco["to"])
    return clientes


def _url() -> str:
    if config.PROVEDOR == "360dialog":
        return "https://waba-v2.360dialog.io/messages"
    return f"https://graph.facebook.com/{config.GRAPH_VERSION}/{config.WHATSAPP_PHONE_NUMBER_ID}/messages"


def _headers() -> dict:
    if config.PROVEDOR == "360dialog":
        return {"D360-API-KEY": config.D360_API_KEY}
    return {"Authorization": f"Bearer {config.WHATSAPP_TOKEN}"}


async def enviar_texto(para: str, texto: str):
    # O WhatsApp aceita até 4096 caracteres por mensagem.
    partes = [texto[i:i + 4000] for i in range(0, len(texto), 4000)] or [""]
    async with httpx.AsyncClient(timeout=20) as cli:
        for parte in partes:
            r = await cli.post(_url(), headers=_headers(), json={
                "messaging_product": "whatsapp",
                "to": para,
                "type": "text",
                "text": {"body": parte, "preview_url": False},
            })
            if r.status_code >= 400:
                log.error("Falha ao enviar para %s: %s %s", para, r.status_code, r.text)


async def marcar_lida_digitando(wamid: str):
    """Marca como lida e mostra 'digitando...' enquanto a IA pensa (melhor esforço)."""
    try:
        async with httpx.AsyncClient(timeout=10) as cli:
            await cli.post(_url(), headers=_headers(), json={
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": wamid,
                "typing_indicator": {"type": "text"},
            })
    except httpx.HTTPError as e:
        log.warning("Não consegui marcar como lida: %s", e)
