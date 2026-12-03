"""Comando de teste ao vivo do Mapa do NEXUS V8 (autorizado por Lucas em 03/12/2026).

Liga e desliga SOMENTE as flags do teste de cancelar/remarcar no receptor e no worker da NIA.
Travas fixas no codigo: so estas 6 variaveis, janela maxima de 12 h (o runtime ainda limita a 24 h e
expira sozinho), nunca a sessao protegida, so a sessao de teste v8s-*, nenhum outro servico.
Segredo so por ambiente: RENDER_API_KEY. Nao envia mensagem a ninguem e nao toca no banco.
"""
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone

API = 'https://api.render.com/v1'
SERVICES = {'receptor': 'srv-dbt3p661egvs73fb8q7g', 'worker': 'srv-dbrclc56e07s73b94ceg'}
PROTECTED = 'v8s-solo-20261119-a'
MAX_HOURS = 12
EXPIRED = '2000-01-01T00:00:00+00:00'
KEYS = ('NEXUS_V8_NATIVE_SCHEMA_READY', 'NEXUS_V8_NATIVE_AUTHORITY_UNTIL', 'NEXUS_V8_NATIVE_ALLOWED_SESSIONS_JSON',
        'NEXUS_V8_BOOKING_CHANGES_ENABLED', 'NEXUS_V8_NATIVE_CANCEL_APPROVED', 'NEXUS_V8_NATIVE_RESCHEDULE_APPROVED')


class Recusado(Exception):
    pass


def _call(method, path, body=None, key=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        'Authorization': 'Bearer ' + key, 'Accept': 'application/json', 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def _now():
    return datetime.now(timezone.utc)


def valores_ligar(horas, sessao, agora):
    if horas is None:
        ate = 'SEM_PRAZO'
    elif type(horas) not in (int, float) or not 0 < horas <= MAX_HOURS:
        raise Recusado('janela invalida: de 0 a %d horas' % MAX_HOURS)
    else:
        ate = (agora + timedelta(hours=horas)).strftime('%Y-%m-%dT%H:%M:%S+00:00')
    vals = {'NEXUS_V8_NATIVE_SCHEMA_READY': 'YES',
            'NEXUS_V8_NATIVE_AUTHORITY_UNTIL': ate,
            'NEXUS_V8_BOOKING_CHANGES_ENABLED': 'YES', 'NEXUS_V8_NATIVE_CANCEL_APPROVED': 'YES',
            'NEXUS_V8_NATIVE_RESCHEDULE_APPROVED': 'YES'}
    if sessao:
        if not isinstance(sessao, str) or not sessao.startswith('v8s-') or sessao == PROTECTED:
            raise Recusado('sessao de teste invalida')
        vals['NEXUS_V8_NATIVE_ALLOWED_SESSIONS_JSON'] = json.dumps([sessao])
    return vals


def valores_parar():
    return {'NEXUS_V8_NATIVE_AUTHORITY_UNTIL': EXPIRED, 'NEXUS_V8_BOOKING_CHANGES_ENABLED': 'NO',
            'NEXUS_V8_NATIVE_CANCEL_APPROVED': 'NO', 'NEXUS_V8_NATIVE_RESCHEDULE_APPROVED': 'NO'}


def _aplicar(vals, key, call):
    for nome, sid in SERVICES.items():
        for k, v in vals.items():
            if k not in KEYS:
                raise Recusado('variavel fora do escopo')
            call('PUT', '/services/%s/env-vars/%s' % (sid, k), {'value': v}, key)
        call('POST', '/services/%s/deploys' % sid, {}, key)


def ligar(horas, key, sessao=None, call=_call, agora=None):
    vals = valores_ligar(horas, sessao, agora or _now())
    _aplicar(vals, key, call)
    print('TESTE_AO_VIVO ligado ate', vals['NEXUS_V8_NATIVE_AUTHORITY_UNTIL'], flush=True)
    return {'ligado': True, 'ate': vals['NEXUS_V8_NATIVE_AUTHORITY_UNTIL']}


def parar(key, call=_call):
    _aplicar(valores_parar(), key, call)
    print('TESTE_AO_VIVO desligado', flush=True)
    return {'ligado': False}


def estado(key, call=_call, agora=None):
    agora = agora or _now()
    out = {}
    for nome, sid in SERVICES.items():
        env = {}
        for item in call('GET', '/services/%s/env-vars' % sid, None, key):
            e = item.get('envVar', item)
            if e.get('key') in KEYS:
                env[e['key']] = e.get('value')
        try:
            raw = env.get('NEXUS_V8_NATIVE_AUTHORITY_UNTIL', EXPIRED)
            ate = datetime.max.replace(tzinfo=timezone.utc) if raw == 'SEM_PRAZO' else datetime.fromisoformat(raw)
        except ValueError:
            ate = datetime.fromisoformat(EXPIRED)
        on = (ate > agora and env.get('NEXUS_V8_BOOKING_CHANGES_ENABLED') == 'YES'
              and env.get('NEXUS_V8_NATIVE_CANCEL_APPROVED') == 'YES')
        out[nome] = {'ligado': on, 'ate': env.get('NEXUS_V8_NATIVE_AUTHORITY_UNTIL')}
    return {'servicos': out, 'ligado': all(v['ligado'] for v in out.values())}
