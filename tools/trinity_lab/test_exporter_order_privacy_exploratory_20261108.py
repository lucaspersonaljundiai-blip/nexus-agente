"""Exploratory synthetic QA for the exact GitHub SHA ef5f15d exporter (not committed)."""
import contextlib, io, json, random, unittest
from unittest.mock import patch
import render_request_evidence as tool

SECRET = 'SYNTHETIC_PRIVATE_QUERY_46'
STAMP = '2026-11-08T12:00:00.123456789Z'

def row(identity, path='/webhooks/whatsapp?token='+SECRET,
        stamp=STAMP, status='503', method='POST'):
    return {'id': identity, 'timestamp': stamp, 'message':'patient='+SECRET,
            'labels':[{'name':k,'value':v} for k,v in (
                ('type','request'),('method',method),('path',path),('statusCode',status))]}

def run(payload):
    output=io.StringIO()
    with patch('sys.stdin',io.StringIO(json.dumps(payload))),contextlib.redirect_stdout(output):
        code=tool.main()
    return code,output.getvalue()

class ExtraExporterTests(unittest.TestCase):
    def test_permutations_of_synthetic_request_rows_are_canonical(self):
        rng=random.Random(202611081205)
        baseline=[
            row('id_1','/webhooks/whatsapp?token='+SECRET),
            row('id_2','/healthz?token='+SECRET,status='200',method='GET'),
            row('id_3','/operator/calendar/read?utm_source='+SECRET, status='400',method='GET'),
            row('id_4','/patients/'+SECRET,status='404',method='GET'),
            row('id_5','/operator/login/callback?code='+SECRET, status='302',method='GET'),
            row('id_6','/webhooks/whatsapp?token='+SECRET,stamp='2026-11-08T12:00:00.123456788Z'),
        ]
        expected=None
        for _ in range(1000):
            copy=list(baseline)
            rng.shuffle(copy)
            status, output=run({'logs':copy,'hasMore':False})
            self.assertEqual(status,0)
            self.assertNotIn(SECRET,output)
            self.assertNotIn('id_',output)
            if expected is None: expected=output
            self.assertEqual(output,expected)
        self.assertEqual(len(json.loads(expected)['requests']),6)

    def test_equivalent_duplicate_time_invariant_in_250_random_permutations(self):
        rng=random.Random(250)
        baseline=[row('duplicate',stamp='2026-11-08T12:00:00.1Z'),
                  row('duplicate',stamp='2026-11-08T12:00:00.100000000Z'),
                  row('independent',stamp='2026-11-08T12:00:00.1Z',path='/healthz')]
        expected=None
        for _ in range(250):
            records=list(baseline);rng.shuffle(records)
            status,output=run({'logs':records,'hasMore':False})
            self.assertEqual(status,0)
            self.assertNotIn(SECRET,output)
            if expected is None: expected=output
            self.assertEqual(output,expected)
        self.assertEqual(len(json.loads(expected)['requests']),2)

    def test_fails_closed_for_conflicting_private_identity(self):
        for field in ('path','status','method','stamp'):
            baseline=row('duplicate')
            diffs={'path':row('duplicate',path='/webhooks/whatsapp?token='+SECRET+'X'),
                   'status':row('duplicate',status='200'),
                   'method':row('duplicate',method='GET'),
                   'stamp':row('duplicate',stamp='2026-11-08T12:00:00.2Z')}
            status,output=run({'logs':[baseline,diffs[field]],'hasMore':False})
            self.assertEqual(status,2,field)
            self.assertEqual(json.loads(output),{'requests':[],'error':'invalid_input'})
            self.assertNotIn(SECRET,output)

    def test_malformed_page_shapes_and_embedded_secrets_rejected(self):
        cases=[None,[],{}, {'logs':[]},
            {'hasMore':True,'logs':[row('id1')]},
            {'hasMore':False,'logs':None},
            {'hasMore':False,'logs':[None]},
            {'hasMore':False,'logs':[],'error':SECRET},
            {'hasMore':False,'logs':[],'pages':[]},
            {'hasMore':False,'logs':[{'labels':[{'name':'type','value':'request'}]}]},
            {'hasMore':False,'logs':[dict(row('id1'),labels=[{'name':'type','value':'request'}])]},
        ]
        for payload in cases:
            status,output=run(payload)
            self.assertEqual(status,2,repr(payload)[:40]);self.assertNotIn(SECRET,output)

    def test_privacy_on_all_allowlisted_routes(self):
        self.assertEqual(len(tool.PUBLIC_PATHS),30)
        for route in sorted(tool.PUBLIC_PATHS):
            raw=route+'?code='+SECRET+'&state='+SECRET
            safe=tool.safe_request_row(row('private',path=raw))
            self.assertEqual(safe['path'],route,route)
            self.assertNotIn(SECRET,json.dumps(safe))
            if route.endswith('/callback'):
                self.assertNotIn('query_present',safe)
            if route=='/operator/calendar/read':
                self.assertIs(safe['query_present'],True)
            for malicious in (route+'/patient='+SECRET,route+'#'+SECRET):
                self.assertEqual(tool.safe_request_row(row('private',path=malicious))['path'], '[redacted-path]')

if __name__=='__main__': unittest.main(verbosity=2)
