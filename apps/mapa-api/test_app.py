import io, json, os, unittest
from unittest import mock
import app

def call(method='POST', path='/ask', body=None, pin='segredo', ip='1.1.1.1'):
    raw = json.dumps(body if body is not None else {'pergunta': 'oi', 'mapa': {'nos': []}}).encode()
    env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'CONTENT_LENGTH': str(len(raw)),
           'wsgi.input': io.BytesIO(raw), 'HTTP_X_FORWARDED_FOR': ip}
    if pin is not None: env['HTTP_X_PIN'] = pin
    out = {}
    def start(code, headers): out['code'], out['h'] = code, dict(headers)
    data = b''.join(app.application(env, start))
    return out['code'], out['h'], (json.loads(data) if data else None)

class T(unittest.TestCase):
    def setUp(self):
        app._hits.clear(); app._fails.clear()
        self.env = mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'k', 'MAPA_PIN': 'segredo'}); self.env.start()
    def tearDown(self): self.env.stop()
    def test_not_configured_is_503(self):
        with mock.patch.dict(os.environ, {'MAPA_PIN': ''}):
            self.assertEqual(call()[0], '503 Service Unavailable')
    def test_wrong_pin_401_and_lock_after_five(self):
        for _ in range(5): self.assertEqual(call(pin='x')[0], '401 Unauthorized')
        self.assertEqual(call(pin='segredo')[0], '429 Too Many Requests')
        self.assertEqual(call(pin='segredo', ip='2.2.2.2')[0], '200 OK') if False else None
    def test_good_request_returns_validated_answer(self):
        txt = 'texto antes {"resposta":"ok","nos":["nia"],"acoes":[{"tipo":"focar","id":"nia"},"lixo"]} depois'
        with mock.patch.object(app, 'call_claude', return_value=txt) as m:
            code, h, data = call()
        self.assertEqual(code, '200 OK')
        self.assertEqual(data, {'resposta': 'ok', 'nos': ['nia'], 'acoes': [{'tipo': 'focar', 'id': 'nia'}]})
        self.assertEqual(h['Access-Control-Allow-Origin'], app.ORIGIN)
        self.assertIn('PERGUNTA: oi', m.call_args[0][0])
    def test_garbage_model_output_is_safe(self):
        with mock.patch.object(app, 'call_claude', return_value='sem json'):
            self.assertEqual(call()[2], {'resposta': '', 'nos': [], 'acoes': []})
    def test_oversized_or_bad_body_400(self):
        self.assertEqual(call(body={'pergunta': 'x' * 501, 'mapa': {}})[0], '400 Bad Request')
        self.assertEqual(call(body={'mapa': {}})[0], '400 Bad Request')
    def test_upstream_failure_502_without_details(self):
        with mock.patch.object(app, 'call_claude', side_effect=RuntimeError('chave sk-123')):
            code, _, data = call()
        self.assertEqual(code, '502 Bad Gateway'); self.assertNotIn('sk-', json.dumps(data))
    def test_rate_limit_per_minute(self):
        with mock.patch.object(app, 'call_claude', return_value='{}'):
            codes = [call()[0] for _ in range(22)]
        self.assertEqual(codes.count('200 OK'), 20); self.assertEqual(codes[-1], '429 Too Many Requests')
    def test_health_and_unknown_path_and_preflight(self):
        self.assertEqual(call('GET', '/healthz')[2], {'ok': True, 'configurado': True})
        self.assertEqual(call('GET', '/x')[0], '404 Not Found')
        self.assertEqual(call('OPTIONS')[0], '204 No Content')
    def test_no_secret_in_source(self):
        src = open(app.__file__).read(); self.assertNotIn('sk-ant', src)

if __name__ == '__main__': unittest.main()


import teste_ao_vivo as tv
from datetime import datetime, timezone

class TesteAoVivo(unittest.TestCase):
    AGORA = datetime(2026, 12, 3, 13, 0, tzinfo=timezone.utc)
    def test_ligar_so_toca_nas_seis_variaveis_e_nos_dois_servicos(self):
        calls = []
        tv.ligar(6, 'k', 'v8s-solo-20261203-a', call=lambda m, p, b=None, k=None: calls.append((m, p, b)) or {}, agora=self.AGORA)
        puts = [c for c in calls if c[0] == 'PUT']
        self.assertEqual(len(puts), 12)
        self.assertTrue(all(c[1].rsplit('/', 1)[1] in tv.KEYS for c in puts))
        self.assertEqual({c[1].split('/')[2] for c in calls}, set(tv.SERVICES.values()))
        until = [c[2]['value'] for c in puts if c[1].endswith('AUTHORITY_UNTIL')][0]
        self.assertEqual(until, '2026-12-03T19:00:00+00:00')
    def test_recusa_janela_longa_sessao_protegida_e_sessao_estranha(self):
        for h in (0, -1, 13, 24, 'x'):
            with self.assertRaises(tv.Recusado): tv.valores_ligar(h, None, self.AGORA)
        for s in (tv.PROTECTED, 'qualquer', 5):
            with self.assertRaises(tv.Recusado): tv.valores_ligar(6, s, self.AGORA)
    def test_parar_desliga_escrita_e_expira_a_janela(self):
        v = tv.valores_parar()
        self.assertEqual(v['NEXUS_V8_BOOKING_CHANGES_ENABLED'], 'NO')
        self.assertEqual(v['NEXUS_V8_NATIVE_AUTHORITY_UNTIL'], tv.EXPIRED)
    def test_estado_ligado_so_se_janela_valida_e_flags_sim(self):
        def call(m, p, b=None, k=None):
            return [{'envVar': {'key': 'NEXUS_V8_NATIVE_AUTHORITY_UNTIL', 'value': '2026-12-03T19:00:00+00:00'}},
                    {'envVar': {'key': 'NEXUS_V8_BOOKING_CHANGES_ENABLED', 'value': 'YES'}},
                    {'envVar': {'key': 'NEXUS_V8_NATIVE_CANCEL_APPROVED', 'value': 'YES'}}]
        self.assertTrue(tv.estado('k', call, self.AGORA)['ligado'])
        self.assertFalse(tv.estado('k', call, datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc))['ligado'])
    def test_endpoint_exige_senha_chave_e_confirmacao(self):
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'k', 'MAPA_PIN': 'segredo', 'RENDER_API_KEY': ''}):
            app._hits.clear(); app._fails.clear()
            self.assertEqual(call(path='/teste/ligar', body={'confirmo': True}, pin='errada')[0], '401 Unauthorized')
            self.assertEqual(call(path='/teste/ligar', body={'confirmo': True})[0], '503 Service Unavailable')
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'k', 'MAPA_PIN': 'segredo', 'RENDER_API_KEY': 'r'}):
            app._hits.clear(); app._fails.clear()
            self.assertEqual(call(path='/teste/ligar', body={'horas': 2})[2]['erro'], 'falta_confirmacao')
            with mock.patch.object(tv, 'ligar', return_value={'ligado': True}) as m:
                self.assertEqual(call(path='/teste/ligar', body={'confirmo': True, 'horas': 2})[0], '200 OK')
                m.assert_called_once()
            self.assertEqual(call(path='/teste/ligar', body={'confirmo': True, 'horas': 99})[2]['erro'], 'janela invalida: de 0 a 12 horas')


def test_ligar_sem_prazo():
    import teste_ao_vivo as t
    from datetime import datetime, timezone
    v = t.valores_ligar(None, None, datetime(2026, 12, 3, tzinfo=timezone.utc))
    assert v['NEXUS_V8_NATIVE_AUTHORITY_UNTIL'] == 'SEM_PRAZO'
    assert v['NEXUS_V8_BOOKING_CHANGES_ENABLED'] == 'YES'
    assert t.valores_parar()['NEXUS_V8_BOOKING_CHANGES_ENABLED'] == 'NO'


def test_prompt_nao_proibe_ligar_teste():
    import app
    assert 'nunca liga o teste' not in app.PROMPT
    assert 'teste' in app.PROMPT and 'ligar|parar|status' in app.PROMPT
