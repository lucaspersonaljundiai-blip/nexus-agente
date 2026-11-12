"""Offline tests: no real browser, provider, DB or terminal authority."""
from datetime import datetime,timedelta,timezone
import io
import base64
import unittest
from unittest.mock import patch
from nexus_adaptacao.google_operator_ceremony_admin import (
    wait_for_preparation,preparation_still_valid,READY,PREPARATION_SECONDS,main)
from nexus_adaptacao.google_operator_ceremony import CeremonyApplication,PAGE,RESET
from nexus_adaptacao.google_operator_identification_http import BROWSER_COOKIE

NOW=datetime(2026,11,12,tzinfo=timezone.utc)
class PreparationTests(unittest.TestCase):
    def gate(self,elapsed=7199,wall=7199,answer=READY):
        ticks=iter([0,elapsed]);dates=iter([NOW,NOW+timedelta(seconds=wall)])
        return wait_for_preparation(read=lambda _:answer,monotonic=lambda:next(ticks),utcnow=lambda:next(dates))
    def test_boundary(self):
        self.assertTrue(self.gate(0,0));self.assertTrue(self.gate())
        for elapsed,wall in ((7200,7199),(7199,7200),(-1,0),(0,-1),(7201,7201)):
            with self.subTest(elapsed=elapsed,wall=wall),self.assertRaises(ValueError):self.gate(elapsed,wall)
    def test_deadline_rechecked_after_ready_before_authorization(self):
        for elapsed,wall in ((7200,7199),(7199,7200),(-1,0),(0,-1)):
            with self.subTest(elapsed=elapsed,wall=wall),self.assertRaises(ValueError):
                preparation_still_valid((0,NOW),monotonic=lambda:elapsed,
                    utcnow=lambda:NOW+timedelta(seconds=wall))
        preparation_still_valid((0,NOW),monotonic=lambda:7199,
            utcnow=lambda:NOW+timedelta(seconds=7199))
    def test_no_implicit_readiness(self):
        for answer in ('', 'yes', 'ready', READY+' '):
            with self.subTest(answer=answer),self.assertRaises(ValueError):self.gate(answer=answer)
    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError):
            wait_for_preparation(read=lambda _:READY,monotonic=lambda:0,utcnow=lambda:NOW.replace(tzinfo=None))
    def test_cancel_eof_never_authorizes(self):
        with self.assertRaises(EOFError):
            wait_for_preparation(read=lambda _:(_ for _ in ()).throw(EOFError()),
                monotonic=lambda:0,utcnow=lambda:NOW)
    def run_cli(self,answers,argv):
        with patch('sys.stdin.isatty',return_value=True),patch('sys.stdout.isatty',return_value=True),             patch('sys.stdout',new_callable=io.StringIO) as out,patch('sys.stderr',new_callable=io.StringIO),             patch('builtins.input',side_effect=answers),patch('getpass.getpass') as secret,             patch('nexus_adaptacao.google_operator_ceremony_admin.PrivateCeremonyOperator') as operator:
            # patched stdout needs its tty declared too
            out.isatty=lambda:True
            code=main(argv)
            secret.assert_not_called();operator.assert_not_called()
            return code,out.getvalue()
    def test_cli_cancelled_preparation_before_secrets_and_db(self):
        code,output=self.run_cli(['no'],['authorize','--prepare'])
        self.assertEqual(1,code);self.assertIn('no authorization yet',output)
    def test_ready_still_requires_original_private_confirmation(self):
        code,_=self.run_cli([READY,'a'*64,'no'],['authorize','--prepare'])
        self.assertEqual(1,code)
    def test_bad_pair_fails_before_wait_or_secrets(self):
        self.assertEqual(1,self.run_cli([READY,'invalid','no'],['authorize','--prepare'])[0])
    def test_cli_expiry_during_pair_confirmation_or_dsn_never_calls_operator(self):
        from nexus_adaptacao.google_operator_ceremony_admin import AUTHORIZE
        import nexus_adaptacao.google_operator_ceremony_admin as module
        env={'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'a'*32).decode(),
             'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'b'*32).decode()}
        with patch('sys.stdin.isatty',return_value=True),patch('sys.stdout',new_callable=io.StringIO) as out,\
             patch('sys.stderr',io.StringIO()),patch('builtins.input',side_effect=[READY,'a'*64,AUTHORIZE]),\
             patch('getpass.getpass',return_value='postgresql://synthetic.invalid/test'),\
             patch.dict('os.environ',env),patch('time.monotonic',side_effect=[0,1,7200]),\
             patch.object(module,'datetime') as dates,patch.object(module,'PrivateCeremonyOperator') as operator:
            out.isatty=lambda:True
            dates.now.side_effect=[NOW,NOW+timedelta(seconds=1),NOW+timedelta(seconds=7200)]
            self.assertEqual(1,main(['authorize','--prepare']))
            operator.assert_not_called()
            self.assertNotIn('synthetic.invalid',out.getvalue())
    def test_non_tty_denied(self):
        with patch('sys.stdin',io.StringIO()),patch('sys.stdout',io.StringIO()),             patch('sys.stderr',io.StringIO()),patch('getpass.getpass') as secret:
            self.assertEqual(2,main(['authorize','--prepare']));secret.assert_not_called()
    def test_prepare_not_available_for_review_or_approve(self):
        for action in ('review','approve'):
            with patch('sys.stderr',io.StringIO()),self.assertRaises(SystemExit):
                main([action,'--prepare'])
    def test_cookie_is_only_inert_pairing_no_dependencies(self):
        def forbidden(_):raise AssertionError('Dependencies used during preparation')
        app=CeremonyApplication(origin='https://test.invalid',index_key=b'a'*32,components=forbidden,enabled=True)
        for path,method in ((PAGE,'GET'),(RESET,'POST')):
            captured=[]
            env={'PATH_INFO':path,'REQUEST_METHOD':method,'wsgi.url_scheme':'https',
                 'HTTP_HOST':'test.invalid','HTTP_ORIGIN':'https://test.invalid',
                 'HTTP_X_NEXUS_PAIRING_RESET':'1','HTTP_COOKIE':BROWSER_COOKIE+'='+'b'*43}
            result=b''.join(app(env,lambda status,headers:captured.append((status,headers))))
            self.assertEqual('200 OK',captured[0][0])
            cookies=[v for k,v in captured[0][1] if k=='Set-Cookie']
            pair=[c for c in cookies if c.startswith(BROWSER_COOKIE+'=')]
            self.assertEqual(1,len(pair))
            for flag in ('Secure','HttpOnly','SameSite=Lax','Path=/','Max-Age=900'):self.assertIn(flag,pair[0])
            self.assertFalse(any(c.startswith('__Host-nexus_operator_session=') for c in cookies))
            self.assertNotIn(b'APPROVE_THIS_SUBJECT',result)
if __name__=='__main__':unittest.main()
