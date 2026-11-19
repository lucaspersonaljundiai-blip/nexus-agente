"""Consulta de prontidão do WhatsApp a partir da configuração do servidor.

Execute com `python -m scripts.nexus2_whatsapp` no ambiente da integração.
A consulta usa apenas GET e nunca imprime a credencial nem o corpo da API.
"""

from collections.abc import Mapping
import http.client
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


_CONFIG = {
    "NEXUS_META_WABA_ID": r"[1-9][0-9]{4,39}",
    "NEXUS_META_PHONE_NUMBER_ID": r"[1-9][0-9]{4,39}",
    "NEXUS_META_ACCESS_TOKEN": r"[!-~]{16,4096}",
    "NEXUS_META_GRAPH_VERSION": r"v[1-9][0-9]{0,2}\.[0-9]{1,2}",
}
_STATUS = frozenset({"AVAILABLE", "LIMITED", "BLOCKED"})
_ENTIDADES = ("PHONE_NUMBER", "WABA", "BUSINESS", "APP")
_MAX_RESPONSE = 65536


class _SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get(url, token):
    request = Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with build_opener(_SemRedirecionamento()).open(request, timeout=10) as response:
            return response.status, response.read(_MAX_RESPONSE + 1)
    except HTTPError as error:
        with error:
            return error.code, error.read(_MAX_RESPONSE + 1)


def _resultado_invalido():
    return {"estado": "RESPOSTA_INVALIDA"}


def _diagnostico(body, *, linha, conta):
    if not isinstance(body, dict) or body.get("id") != linha:
        return {"estado": "VINCULO_NAO_CONFIRMADO"}
    health = body.get("health_status")
    if not isinstance(health, dict):
        return _resultado_invalido()
    status = health.get("can_send_message")
    entities = health.get("entities")
    if not isinstance(status, str) or status not in _STATUS or not isinstance(entities, list):
        return _resultado_invalido()

    vinculos = {"PHONE_NUMBER": linha, "WABA": conta}
    niveis = {}
    for entity in entities:
        if not isinstance(entity, dict):
            return _resultado_invalido()
        tipo = entity.get("entity_type")
        if tipo not in _ENTIDADES:
            continue
        nivel = entity.get("can_send_message")
        if tipo in niveis or not isinstance(nivel, str) or nivel not in _STATUS:
            return _resultado_invalido()
        if tipo in vinculos and entity.get("id") != vinculos[tipo]:
            return {"estado": "VINCULO_NAO_CONFIRMADO"}
        erros = entity.get("errors", [])
        if not isinstance(erros, list):
            return _resultado_invalido()
        codigos = sorted({
            erro["error_code"] for erro in erros
            if isinstance(erro, dict) and type(erro.get("error_code")) is int
            and 0 < erro["error_code"] <= 99999999
        })
        niveis[tipo] = {"estado": nivel, "codigos": codigos}

    if not all(tipo in niveis for tipo in _ENTIDADES):
        return {"estado": "VINCULO_NAO_CONFIRMADO", "entidades": niveis}
    niveis_observados = {nivel["estado"] for nivel in niveis.values()} | {status}
    estado = next(nivel for nivel in ("BLOCKED", "LIMITED", "AVAILABLE") if nivel in niveis_observados)
    return {"estado": estado, "entidades": niveis}


def consultar_whatsapp(env: Mapping[str, str], *, get=_get):
    """Identifica a prontidão informada pela Meta para a linha e conta configuradas."""
    ausentes = [nome for nome in _CONFIG if not env.get(nome)]
    invalidos = [nome for nome, padrao in _CONFIG.items()
                 if nome not in ausentes and not re.fullmatch(padrao, env[nome])]
    if ausentes or invalidos:
        return {"estado": "CONFIGURACAO_PENDENTE", "ausentes": ausentes, "invalidos": invalidos}

    linha = env["NEXUS_META_PHONE_NUMBER_ID"]
    versao = env["NEXUS_META_GRAPH_VERSION"]
    url = f"https://graph.facebook.com/{versao}/{linha}?fields=health_status"
    try:
        http_status, raw = get(url, env["NEXUS_META_ACCESS_TOKEN"])
    except (OSError, URLError, http.client.HTTPException):
        return {"estado": "META_INDISPONIVEL"}
    if len(raw) > _MAX_RESPONSE:
        return _resultado_invalido()
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        if http_status != 200:
            return {"estado": "ERRO_META", "http_status": http_status}
        return _resultado_invalido()

    if http_status != 200 or isinstance(body, dict) and "error" in body:
        erro = body.get("error") if isinstance(body, dict) else None
        codigo = erro.get("code") if isinstance(erro, dict) else None
        resultado = {"estado": "ERRO_META", "http_status": http_status}
        if type(codigo) is int and 0 < codigo <= 99999999:
            resultado["codigo"] = codigo
        return resultado
    return _diagnostico(body, linha=linha, conta=env["NEXUS_META_WABA_ID"])


def main():
    resultado = consultar_whatsapp(os.environ)
    print(json.dumps(resultado, ensure_ascii=False))
    return 0 if resultado["estado"] == "AVAILABLE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
