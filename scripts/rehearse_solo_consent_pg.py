"""Disposable PG18 consent persistence with runtime ACL and real SQL.

Only connection target/TLS identity is adapted to the fixed local fixture.
No Meta/Google, actual contacts or connected databases are used.
"""
import unittest,json
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
import rehearse_private_approval_structure as private
from rehearse_current_runtime_acl import replay
from nexus_adaptacao import family_consent_only as consent
acl=private.acl

class FixtureCursor:
    def __init__(self,c):self.c=c
    def __enter__(self):return self
    def __exit__(self,*args):self.c.close()
    def execute(self,q,p=None):
        if "SELECT current_user='nexus_pilot_runtime_v1'" in q:
            q=q.replace('COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)','true');p=('nexus_test',)
        return self.c.execute(q,p)
    def __getattr__(self,k):return getattr(self.c,k)
class FixtureConnection:
    def __enter__(self):self.con=acl.runtime();return self
    def __exit__(self,*args):return self.con.__exit__(*args)
    def cursor(self):return FixtureCursor(self.con.cursor())

class SoloConsentPG(unittest.TestCase):
    def setUp(self):
        acl.reset()
        receipt=json.loads((private.ROOT/'docs/evidence/integrated-runtime-acl-audit-20261114.json').read_text())
        with acl.owner() as con:replay(acl,receipt['relations'],{})
        # replay owns its own fixture connections; SQL never targets live data.
        self.now=datetime.now(timezone.utc);self.contact='c'*64
        self.env={'NEXUS_FAMILY_CONSENT_PROFILE':'solo-current-v1','NEXUS_META_POSTGRES_DSN':'postgresql://nexus_pilot_runtime_v1:fixture@dpg-dbqggalbedkc73dhkn30-a/nexus_whatsapp_inbox_teste'}
        with acl.owner() as con:acl.insert(con,'public.nexus_family_pilot_contacts',dict(clinic_id=acl.CLINIC,role='PAI',contact_digest=self.contact,consent_confirmed=False))
    def intent(self,action='ACEITO',stamp=None):
        return dict(contact=self.contact,event=('a' if action=='ACEITO' else 'b')*64,action=action,timestamp=stamp or int(self.now.timestamp()),opens=self.now-timedelta(minutes=1),closes=self.now+timedelta(minutes=5))
    def persist(self,intent):
        with patch.object(consent,'CLINIC',acl.CLINIC),patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=FixtureConnection()):consent.persist(intent,self.env)
    def state(self):
        with acl.owner() as con:return con.execute('SELECT consent_confirmed FROM public.nexus_family_pilot_contacts').fetchone(),con.execute('SELECT delivery_state,reply_text FROM public.nexus_family_pilot_events').fetchall()
    def test_accept_persists_without_outbound_and_replay_is_idempotent(self):
        i=self.intent();self.persist(i);self.persist(i)
        self.assertEqual(self.state(),((True,),[('none','')]))
    def test_unregistered_sender_cannot_consent(self):
        i=self.intent();i['contact']='d'*64
        with self.assertRaises(PermissionError):self.persist(i)
        self.assertEqual(self.state(),((False,),[]))
    def test_stop_wins_over_same_timestamp_accept(self):
        self.persist(self.intent('PARAR'));self.persist(self.intent('ACEITO'))
        self.assertEqual(self.state()[0],(False,))
    def test_second_participant_refuses_single_profile(self):
        with acl.owner() as con:acl.insert(con,'public.nexus_family_pilot_contacts',dict(clinic_id=acl.CLINIC,role='ESPOSA',contact_digest='d'*64,consent_confirmed=False))
        with self.assertRaises(PermissionError):self.persist(self.intent())
        with acl.owner() as con:self.assertEqual(con.execute('SELECT count(*) FROM public.nexus_family_pilot_events').fetchone(),(0,))

def run():
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SoloConsentPG))
    print('SOLO_CONSENT_PG_RESULT '+json.dumps(dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),connected_execution=False)))
    return 0 if r.wasSuccessful() else 1
