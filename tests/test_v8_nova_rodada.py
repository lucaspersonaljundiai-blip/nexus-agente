import json
import unittest
from datetime import datetime, timezone

from scripts.v8_nova_rodada import KEY, nova_rodada

B = dict(session_id='v8s-solo-20261119-a', clinic_id='solo', calendar_id='cal@example.test',
         sender='5500000000000', phone_id='1')


class NovaRodadaTests(unittest.TestCase):
    def run_it(self, sid):
        seen = {}
        def prep(env, **kw):
            seen.update(env=env, **kw)
            return {'status': 'PREPARED'}
        out = nova_rodada({KEY: json.dumps(B)}, sid, prepare=prep,
                          now=datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc))
        return out, seen

    def test_only_session_id_changes(self):
        (res, binding), seen = self.run_it('v8s-solo-20261203-a')
        self.assertEqual(res['status'], 'PREPARED')
        self.assertEqual({k: v for k, v in binding.items() if k != 'session_id'},
                         {k: v for k, v in B.items() if k != 'session_id'})
        self.assertEqual(json.loads(seen['env'][KEY])['session_id'], 'v8s-solo-20261203-a')
        self.assertEqual(seen['expires_at'], '2026-12-04T15:59:00Z')

    def test_protected_and_same_id_refused(self):
        for sid in ('v8s-solo-20261119-a', 'v8s-solo-20261120-b', 'x', None):
            with self.assertRaises(PermissionError):
                self.run_it(sid)


if __name__ == '__main__':
    unittest.main()
