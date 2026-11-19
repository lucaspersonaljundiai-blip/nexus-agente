"""Consulta de prontidão do WhatsApp a partir da configuração do servidor.

Execute com `python -m scripts.nexus2_whatsapp` no ambiente da integração.
A consulta usa apenas GET e nunca imprime a credencial nem o corpo da API.
`python -m scripts.nexus2_whatsapp --pilot` valida a mídia e a prontidão
da conta configurada antes de qualquer envio do piloto.

O piloto configurável usa NEXUS_META_PILOT_ENABLED=YES e o mesmo vínculo de
conta, número, aplicativo, versão, callback e destinatário nos dois serviços.
O aplicativo do piloto precisa estar inscrito na conta com o callback
configurado em NEXUS_META_CALLBACK_URL. O receptor usa NEXUS_META_APP_SECRET,
NEXUS_META_VERIFY_TOKEN e NEXUS_META_INGRESS_SERVICE_ID. O worker usa o mesmo
app secret e recebe NEXUS_META_ACCESS_TOKEN exclusivamente no ambiente privado.
A gravação aprovada fica em private_assets/v8_welcome.mp3 no worker privado.
"""

from collections.abc import Mapping
from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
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


@dataclass(frozen=True)
class PilotMetaBinding:
    waba_id: str
    phone_id: str
    app_id: str
    version: str
    callback: str
    recipient: str
    companion_app_id: str | None = None

    @classmethod
    def from_env(cls, env):
        mode = env.get('NEXUS_META_PILOT_ENABLED')
        if mode is None:
            return None
        if mode != 'YES':
            raise PermissionError('Invalid configured Meta pilot mode')
        values = {
            'waba_id': env.get('NEXUS_META_WABA_ID', ''),
            'phone_id': env.get('NEXUS_META_PHONE_NUMBER_ID', ''),
            'app_id': env.get('NEXUS_META_APP_ID', ''),
            'version': env.get('NEXUS_META_GRAPH_VERSION', ''),
            'callback': env.get('NEXUS_META_CALLBACK_URL', ''),
            'recipient': env.get('NEXUS_META_TEST_RECIPIENT', ''),
            'companion_app_id': env.get('NEXUS_META_COMPANION_APP_ID'),
        }
        ids = [values['waba_id'], values['phone_id'], values['app_id']]
        if values['companion_app_id'] is not None:
            ids.append(values['companion_app_id'])
        if (any(not re.fullmatch(_CONFIG['NEXUS_META_WABA_ID'], value) for value in ids)
                or len(set(ids)) != len(ids)
                or not re.fullmatch(r'v[1-9][0-9]?\.[0-9]{1,2}', values['version'])
                or not re.fullmatch(r'[1-9][0-9]{9,14}', values['recipient'])
                or not re.fullmatch(r'https://[a-z0-9.-]{1,253}/webhooks/whatsapp/v7',
                                    values['callback'])):
            raise PermissionError('Incomplete or invalid Meta pilot binding')
        return cls(**values)

    @property
    def host(self):
        return urlsplit(self.callback).netloc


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


def _diagnostico(body, *, linha, conta, app=None):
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
    if app is not None:
        vinculos["APP"] = app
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
    app = env.get("NEXUS_META_APP_ID")
    if app is not None and not re.fullmatch(_CONFIG["NEXUS_META_WABA_ID"], app):
        invalidos.append("NEXUS_META_APP_ID")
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
    return _diagnostico(body, linha=linha, conta=env["NEXUS_META_WABA_ID"], app=app)


def verificar_piloto(env, *, root, get=_get):
    """Verifica o piloto sem modificar a Meta, o banco ou o calendário."""
    from .v6_exclusive_meta_line import LEGACY_META, V6ExclusiveMetaLine
    from .v6_welcome_assets import load_welcome_assets
    from .v7_reviewed_media import load_audio_release, load_v8_welcome

    resultado = {"estado": "PILOTO_PENDENTE", "midia": {}}
    for nome, carregar in (
        ("audio_abertura", load_v8_welcome),
        ("audios_atendimento", load_audio_release),
        ("kit_apresentacao", load_welcome_assets),
    ):
        try:
            carregar(root)
        except (OSError, ValueError, TypeError, KeyError):
            resultado["midia"][nome] = "PENDENTE"
        else:
            resultado["midia"][nome] = "VALIDADA"

    try:
        binding = PilotMetaBinding.from_env(env)
        if binding is None:
            resultado["meta"] = {"estado": "CONFIGURACAO_PILOTO_AUSENTE"}
            return resultado
        if (binding.waba_id == LEGACY_META.waba_id or binding.phone_id == LEGACY_META.phone_id
                or binding.app_id == LEGACY_META.app_id):
            resultado["meta"] = {"estado": "CONTA_OU_APP_ANTIGO"}
            return resultado
        # Validate the worker's exact token requirements before making a GET.
        V6ExclusiveMetaLine.from_env(env)
    except (PermissionError, KeyError, TypeError, ValueError):
        resultado["meta"] = {"estado": "CONFIGURACAO_PILOTO_INVALIDA"}
        return resultado
    resultado["meta"] = consultar_whatsapp(env, get=get)
    if (resultado["meta"]["estado"] == "AVAILABLE"
            and all(status == "VALIDADA" for status in resultado["midia"].values())):
        resultado["estado"] = "CONTA_E_MIDIA_VALIDADAS"
    return resultado


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if args == ["--pilot"]:
        resultado = verificar_piloto(os.environ, root=Path(__file__).resolve().parents[1])
    elif not args:
        resultado = consultar_whatsapp(os.environ)
    else:
        print("Uso: python -m scripts.nexus2_whatsapp [--pilot]", file=sys.stderr)
        return 2
    print(json.dumps(resultado, ensure_ascii=False))
    return 0 if resultado["estado"] in {"AVAILABLE", "CONTA_E_MIDIA_VALIDADAS"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
