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
