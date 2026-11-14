"""Synthetic encrypted records only: identity, redaction and fail-closed checks."""
import importlib.util
from pathlib import Path
import unittest
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('scope_plan', ROOT / 'scripts/inspect_next_pilot_scope_plan.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


class Provider:
    def active(self): return 'render-v1', b'e' * 32
    def get(self, key):
        if key != 'render-v1': raise ValueError()
        return b'e' * 32


class Cursor:
    def __init__(self, rows): self.rows = iter(rows); self.queries = []
    def execute(self, query, params=None):
        # Every statement in protected inspection must be a plain SELECT;
        # any attempted store connection is separately rejected.
        assert query.startswith('SELECT ')
        assert not any(term in query for term in ('FOR UPDATE', 'FOR SHARE', 'nextval(', 'setval('))
        self.queries.append(query)
    def fetchone(self): return next(self.rows)


class ScopePlanTests(unittest.TestCase):
    def setUp(self):
        self.fields = dict(operator_id='fixture-operator', clinic_id='fixture-clinic',
            calendar_id='fixture-calendar', google_account='fixture-subject')
        self.index = b'i' * 32
        self.cipher = p.EnvelopeCipher(Provider())
        self.now = datetime.now(timezone.utc)
        self.group = p._binding(p.VerifiedAccountBinding(self.fields['clinic_id'], self.fields['calendar_id'], self.fields['google_account']), self.index)

    def seal(self, purpose, locator, data):
        return self.cipher.seal(purpose, locator, p._json(data))

    def read_payload(self):
        return dict(clinic_id=self.fields['clinic_id'], calendar_id=self.fields['calendar_id'],
            google_account=self.fields['google_account'], access_token='A'*40, refresh_token='R'*40,
            expires_at=(self.now+timedelta(hours=1)).isoformat(),
            granted_scopes=['https://www.googleapis.com/auth/calendar.events.readonly','openid'])

    def rows(self):
        f, i = self.fields, self.index
        store = p.PostgresOperatorLoginStore(p.forbidden_connect, self.cipher, index_key=i)
        sh = store._index('subject',['https://accounts.google.com',f['google_account']])
        principal = dict(issuer='https://accounts.google.com',subject=f['google_account'],
            operator_id=f['operator_id'],clinic_id=f['clinic_id'],calendar_id=f['calendar_id'],google_link_authorized=True)
        vault = p.PostgresWriteCredentialVault(p.forbidden_connect,self.cipher,index_key=i,clock=lambda:self.now)
        wh = vault._binding_fields(f)
        enrollment = p._digest(i,'write-enrollment-metadata-v1',['fixture-enrollment'])
        reference = p._digest(i,'write-credential-reference-v1',[wh.hex(),enrollment.hex()])
        from nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
        write = dict(f,access_token='A'*40,refresh_token='R'*40,
            expires_at=(self.now+timedelta(hours=1)).isoformat(),granted_scopes=list(WRITE_SCOPES),enrollment_reference='fixture-enrollment')
        scope = dict(f,professional_id='profissional-piloto',unit_id='unidade-piloto')
        rh = p._digest(i,'calendar-read-policy-binding',list(f.values()))
        ph = p._digest(i,'google-write-policy-binding-v1',list(scope.values()))
        return [
            (store._index('clinic',[f['clinic_id']]),True,*self.seal('operator-principal',sh,principal)),
            self.seal('tokens',self.group,self.read_payload()), (True,),
            (reference,enrollment,*self.seal('google-write-credential-v1',wh+reference,write)), (True,),
            (True,True,True,False,False,*self.seal('calendar-read-policy',rh,dict(scope,calendar_timezone='America/Sao_Paulo'))),
            (True,False,False,False,False,False,False,True,False,*self.seal('google-write-policy-v1',ph,dict(scope,policy_ref='fixture-policy',consent_ref='fixture-consent',credential_ref=reference.hex()))),
            (True,), (True,), (True,), (False,False)]

    def run_inspect(self, rows):
        cur=Cursor(rows)
        result=p.inspect(cur,self.cipher,self.index,self.fields)
        self.assertEqual(len(cur.queries),11)
        text=p.json.dumps(result)
        for secret in ('A'*40,'R'*40,self.group.hex(),self.fields['google_account'],self.fields['calendar_id']):
            self.assertNotIn(secret,text)
        return result

    def test_real_source_pins_and_literal_parse(self):
        self.assertEqual(p.load_binding()['clinic_id'],'nexus-piloto')

    def test_good_binding_yields_fingerprint_without_authority(self):
        result=self.run_inspect(self.rows())
        self.assertTrue(result['binding_eligible_for_acl_proposal'])
        self.assertEqual(len(result['plan_fingerprint']),64)
        self.assertFalse(result['custody_approved'])
        self.assertFalse(result['pilot_started'])
        self.assertFalse(result['provider_called'])

    def test_expired_access_keeps_identity_but_not_current_credential(self):
        rows=self.rows(); payload=self.read_payload()
        payload['expires_at']=(self.now-timedelta(hours=1)).isoformat()
        rows[1]=self.seal('tokens',self.group,payload)
        result=self.run_inspect(rows)
        self.assertTrue(result['binding_eligible_for_acl_proposal'])
        self.assertFalse(result['checks']['read_access_token_current'])

    def test_expired_policies_do_not_masquerade_as_current(self):
        rows=self.rows(); rows[5]=(False,)+rows[5][1:];rows[6]=(False,)+rows[6][1:]
        result=self.run_inspect(rows)
        self.assertTrue(result['binding_eligible_for_acl_proposal'])
        self.assertFalse(result['checks']['read_policy_current_and_enabled'])
        self.assertFalse(result['checks']['write_policy_current'])

    def test_foreign_read_account_refused(self):
        rows=self.rows();payload=self.read_payload();payload['google_account']='foreign'
        rows[1]=self.seal('tokens',self.group,payload)
        with self.assertRaises(ValueError):self.run_inspect(rows)

    def test_wrong_read_scopes_refused(self):
        payload=self.read_payload();payload['granted_scopes']=['openid']
        with self.assertRaises(ValueError):p.read_credential(self.cipher,self.group,self.seal('tokens',self.group,payload),self.fields,self.now)

    def test_inactive_principal_no_fingerprint(self):
        rows=self.rows();rows[0]=(rows[0][0],False,*rows[0][2:])
        self.assertIsNone(self.run_inspect(rows)['plan_fingerprint'])

    def test_locked_enrollment_or_reused_run_no_fingerprint(self):
        for index in (2,4,7,8,9):
            with self.subTest(index=index):
                rows=self.rows();rows[index]=(False,)
                self.assertIsNone(self.run_inspect(rows)['plan_fingerprint'])

    def test_enabled_write_action_refused(self):
        rows=self.rows();rows[6]=rows[6][:3]+(True,)+rows[6][4:]
        self.assertIsNone(self.run_inspect(rows)['plan_fingerprint'])

    def test_foreign_encrypted_envelope_refused(self):
        rows=self.rows();rows[1]=self.seal('tokens',b'x'*32,self.read_payload())
        with self.assertRaises(RuntimeError):self.run_inspect(rows)

    def test_secondary_transaction_forbidden(self):
        with self.assertRaises(PermissionError):p.forbidden_connect()


if __name__=='__main__':unittest.main()
