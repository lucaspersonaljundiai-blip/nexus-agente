"""Offline opt-in policy and real journal/sender binding regression fixtures."""
from contextlib import closing
from unittest.mock import patch
import os, sqlite3, unittest
import test_family_ephemeral_recipient as fixture
from nexus_adaptacao.family_role_policy import allowed_patient_roles, role_allowed
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao.meta_config_startup_audit import status

OPT = {'NEXUS_FAMILY_MULTI_ROLE_APPROVED':'1',
       'NEXUS_FAMILY_SEND_ALLOWED_ROLES':'PAI,ESPOSA,MAE,IRMA'}

class PolicyTests(unittest.TestCase):
    def test_default_is_exactly_pai(self):
        self.assertEqual(allowed_patient_roles({}), ('PAI',))
        for role in ('ESPOSA','MAE','IRMA','MEDICO','OWNER',None):
            self.assertFalse(role_allowed(role,{}))
    def test_explicit_known_patient_roles_only(self):
        self.assertEqual(set(allowed_patient_roles(OPT)), {'PAI','ESPOSA','MAE','IRMA'})
        self.assertFalse(role_allowed('MEDICO',OPT))
    def test_malformed_or_partial_opt_in_fails_closed(self):
        for raw in ('', 'PAI,', 'PAI,PAI','PAI, MAE','PAI,MEDICO','PAI,OWNER','pai','MAE','*',None,[]):
            with self.subTest(raw=raw), self.assertRaises(PermissionError):
                allowed_patient_roles(OPT|{'NEXUS_FAMILY_SEND_ALLOWED_ROLES':raw})
        for value in (None,'','0','true',True):
            with self.subTest(value=value), self.assertRaises(PermissionError):
                allowed_patient_roles(OPT|{'NEXUS_FAMILY_MULTI_ROLE_APPROVED':value})
    def test_owner_is_rejected_before_db_or_transport(self):
        env = OPT | {'NEXUS_META_FAMILY_PILOT_ENABLED':'1',
            'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1','NEXUS_META_FAMILY_SEND_APPROVED':'1',
            'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI','NEXUS_META_ALLOWED_TEST_SENDER':fixture.PATIENT}
        with patch.object(sender.urllib.request,'build_opener') as http, self.assertRaises(PermissionError):
            sender.send_prepared_reply_once(env,clinic_id='nexus-piloto',sender=fixture.PATIENT,event_digest='0'*64)
        http.assert_not_called()
    def test_audit_distinguishes_pin_from_multi(self):
        self.assertTrue(status({'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI'})['family_test_role_pinned'])
        result=status(OPT|{'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI'})
        self.assertTrue(result['family_multi_role_opt_in']);self.assertFalse(result['family_test_role_pinned'])
        self.assertFalse(status(OPT|{'NEXUS_FAMILY_SEND_ALLOWED_ROLES':'MEDICO'})['family_role_policy_valid'])

class MultiRoleRegression(fixture.Tests):
    """Run existing real SQLite journal/claim safety cases under opt-in MAE."""
    def setUp(self):
        super().setUp()
        self.policy=patch.dict(os.environ,OPT,clear=True);self.policy.start();self.addCleanup(self.policy.stop)
        self.set_role('MAE')
        self.send_env.update(OPT)
    def set_role(self,role):
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.execute('UPDATE nexus_family_pilot_contacts SET role=?',(role,))
        self.turn['_private_staged']=self.turn['_private_staged'][:-1]+(role,)
    def test_each_additional_patient_role_can_capture(self):
        for role in ('ESPOSA','MAE','IRMA'):
            self.set_role(role);self.capture();self.handoff.cancel()
    def test_default_rejects_non_pai_capture(self):
        with patch.dict(os.environ,{},clear=True),self.assertRaises(PermissionError):self.capture()
    def test_changed_role_after_capture_is_not_same_authority(self):
        self.capture();before=list(self.f.calls)
        self.set_role('IRMA')
        with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(before,self.f.calls)
    def test_revoked_allowlist_blocks_create(self):
        self.capture();before=list(self.f.calls)
        with patch.dict(os.environ,{},clear=True),self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(before,self.f.calls)
    def test_send_env_must_also_explicitly_allow_role(self):
        self.capture();before=list(self.f.calls)
        env={k:v for k,v in self.send_env.items() if k not in OPT}
        with self.assertRaises(PermissionError):self.dispatch(send_env=env)
        self.assertEqual(before,self.f.calls)
    def test_mismatched_role_metadata_cannot_create(self):
        self.turn['_private_staged']=self.turn['_private_staged'][:-1]+('IRMA',)
        self.capture();before=list(self.f.calls)
        with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(before,self.f.calls)
    def selection_fixture(self):
        import hashlib,hmac,json
        from nexus_adaptacao import family_pilot_pg as pilot
        code=pilot._offer_code(self.f.offer,'slot','select',fixture.KEY)
        raw=self.make_raw('wamid.ephemeral.synthetic',code)
        signature='sha256='+hmac.new(fixture.SECRET,raw,hashlib.sha256).hexdigest()
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.execute('UPDATE nexus_family_calendar_selections SET selection_event_digest=?',(self.f.f.source,))
            db.execute('UPDATE nexus_family_pilot_events SET reply_text=?,reply_payload=?',
                       ('fixture selection prompt',json.dumps({'type':'fixture'})))
        args=dict(raw=raw,selection=('nexus-piloto',self.f.f.contact,self.f.offer_id,self.f.f.source),
            clinic_id='nexus-piloto',digest_key=fixture.KEY,phone_id=fixture.PHONE,
            signature=signature,app_secret=fixture.SECRET,routes={'nexus-piloto':fixture.PHONE})
        return args
    def test_selection_role_opt_in_and_exact_replay(self):
        args=self.selection_fixture()
        self.handoff.capture_selection(**args)
        self.assertEqual(self.handoff._entry['role'],'MAE')
        self.handoff.cancel()
        self.handoff.capture_selection(**args)
        self.assertEqual(self.handoff._entry['contact'],self.f.f.contact)
    def test_selection_cross_contact_signed_replay_rejected(self):
        import hashlib,hmac
        from nexus_adaptacao import family_pilot_pg as pilot
        args=self.selection_fixture()
        code=pilot._offer_code(self.f.offer,'slot','select',fixture.KEY)
        raw=self.make_raw('wamid.ephemeral.synthetic',code,sender='5511000000999')
        args.update(raw=raw,signature='sha256='+hmac.new(fixture.SECRET,raw,hashlib.sha256).hexdigest())
        with self.assertRaises(PermissionError):self.handoff.capture_selection(**args)
        self.assertIsNone(self.handoff._entry)
    def test_selection_cannot_release_prompt_after_role_change(self):
        args=self.selection_fixture();self.handoff.capture_selection(**args)
        entry=self.handoff._entry;self.set_role('IRMA')
        with self.assertRaises(PermissionError):self.handoff.dispatch_selection_once(entry,send_env=self.send_env)
        self.assertEqual(self.f.state()[1][0],'none')
    def test_selection_revoked_consent_and_default_fail_closed(self):
        args=self.selection_fixture()
        with patch.dict(os.environ,{},clear=True),self.assertRaises(PermissionError):
            self.handoff.capture_selection(**args)
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=FALSE')
        with self.assertRaises(PermissionError):self.handoff.capture_selection(**args)
    def test_selection_prompt_releases_only_opted_in_current_role(self):
        from datetime import timedelta
        self.selection_fixture()
        self.f.f.now+=timedelta(seconds=1)
        evidence=self.f.renew()
        args=dict(clinic_id='nexus-piloto',contact_digest=self.f.f.contact,offer_id=self.f.offer_id,
                  selection_event_digest=self.f.f.source,evidence_id=evidence,
                  still_active=lambda:True,release=True,expected_role='MAE')
        with patch.dict(os.environ,{},clear=True),self.assertRaises(PermissionError):
            self.f.worker.selection_prompt(**args)
        self.assertEqual(self.f.state()[1][0],'none')
        self.assertTrue(self.f.worker.selection_prompt(**args))
        self.assertEqual(self.f.state()[1][0],'queued')
