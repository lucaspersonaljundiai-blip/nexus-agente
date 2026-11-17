"""Real pinned asset verification + simulated DB/provider boundaries. No PG/network."""
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from pathlib import Path
import unittest

from scripts.v6_welcome_assets import WelcomeAsset,SPECS,load_welcome_assets
from scripts.v6_private_welcome_media import V6MediaStore,V6WelcomeWire,send_bundle_once
from scripts.v6_exclusive_meta_line import V6ExclusiveMetaLine
from scripts.v6_pg_offer_store import V6PgOfferStore
from scripts.v6_pg_ledger import V6PgStore
from scripts.v6_independent_booking import Request
from nexus_integrado.nexus_adaptacao.nia_audio import GraphResult


class DB:
    autocommit=False
    def __init__(self):
        self.result=None;self.rows={};self.allowed=True;self.selected=True
        self.paired=True;self.acl=True;self.commit_unknown=False;self.events=[]
    def cursor(self):return self
    def close(self):pass
    def __enter__(self):return self
    def __exit__(self,kind,*args):
        if kind is None:
            self.events.append('commit')
            if self.commit_unknown:raise OSError('private DB error')
        return False
    def fetchone(self):return self.result
    def execute(self,q,p=()):
        self.result=None
        if q.startswith('SELECT current_user'):
            self.result=(True,True,True,True,True,False,False,False,False) if self.acl else None
        elif q.startswith('SELECT fence_state'):
            now=datetime.now(timezone.utc)
            self.result=('RUNNING' if self.allowed else 'HOLD',True,True,now-timedelta(minutes=1),now+timedelta(minutes=10),now)
        elif q.startswith('SELECT state,selection_event_digest'):
            self.result=('SELECTED' if self.selected else 'OFFERED','a'*64,True)
        elif 'FROM nexus_v6_test.outbound_attempts' in q:
            self.result=(1,) if self.paired else None
        elif q.startswith('INSERT INTO nexus_v6_test.media_attempts'):
            key=p[4:6]
            if key not in self.rows:
                self.rows[key]=('ATTEMPTED',None,None);self.result=(1,)
                self.events.append('claim_'+':'.join(key))
        elif q.startswith('UPDATE nexus_v6_test.media_attempts'):
            key=p[7:9]
            if self.rows.get(key,(None,))[0]=='ATTEMPTED':
                self.rows[key]=p[:3];self.result=(1,)
        elif "phase='UPLOAD'" in q:
            self.result=(1,) if self.rows.get((p[4],'UPLOAD'),(None,))[0]=='ACCEPTED' else None
        else:raise AssertionError('Unexpected simulated SQL')


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=Path(__file__).resolve().parents[1]
        cls.assets=load_welcome_assets(cls.root)
    def setUp(self):
        self.db=DB();connect=lambda:self.db
        self.ledger=V6PgStore(connect,run_id='nia-v6-media-ci',clinic_id='ci',calendar_id='test-ci')
        offers=V6PgOfferStore(connect,run_id='nia-v6-media-ci',clinic_id='ci',sender_digest='d'*64)
        self.authorized=True
        self.store=V6MediaStore(offers=offers,ledger=self.ledger,offer_ref='offer-ci',digest_key=b'k'*32,
            current_authority=lambda:self.authorized,enabled=True)
        @contextmanager
        def lease(req):
            self.db.events.append('lease_active')
            try:yield 'private-lease'
            finally:self.db.events.append('lease_released')
        self.ledger.provider_lease=lease
        self.ledger.provider_lease_active_under_lock=lambda *a:True
        line=V6ExclusiveMetaLine(access_token='t'*64,graph_version='v27.0',enabled=True)
        self.line_calls=0
        def verify(**kw):self.line_calls+=1;return True
        line.verify=verify
        self.wire=V6WelcomeWire(token='t'*64,recipient='5511995814886',line=line,current_authority=lambda:self.authorized)
        self.calls=[];self.outcome='accepted'
        def post(suffix,data,content_type,*,upload):
            self.calls.append((suffix,upload));self.db.events.append('provider')
            self.assertEqual(self.db.events[-2],'commit')
            return GraphResult(self.outcome,('123456789' if upload else 'wamid.ci') if self.outcome=='accepted' else None)
        self.wire.wire._post=post
        self.req=Request('nia-v6-media-ci','ci','v6-media-ci','slot-ci')
    def send(self,assets=None):return send_bundle_once(self.store,self.wire,self.assets if assets is None else assets,request=self.req)
    def test_real_original_assets_hash_size_and_no_extraction(self):
        self.assertEqual(tuple((a.kind,len(a.data)) for a in self.assets),(('IMAGE',1921134),('AUDIO',220020)))
        for a in self.assets:
            self.assertIs(a.validate(),a)
            with self.assertRaises(ValueError):WelcomeAsset(a.kind,a.data[:-1]+bytes([a.data[-1]^1])).validate()
            self.assertNotIn(str(a.data[:16]),repr(a))
    def test_claims_and_leases_before_four_effects_and_no_replay(self):
        self.assertEqual(self.send(),'V6_WELCOME_IMAGE_AUDIO_META_ACCEPTED')
        self.assertEqual(self.calls,[('media',True),('messages',False)]*2)
        self.assertEqual(self.line_calls,4)
        self.assertEqual(len(self.db.rows),4)
        self.assertTrue(all(row[0]=='ACCEPTED' for row in self.db.rows.values()))
        self.assertEqual(self.send(),'V6_WELCOME_ALREADY_ATTEMPTED_OR_DENIED')
        self.assertEqual(len(self.calls),4)
    def test_unknown_or_rejected_upload_never_sends_or_retries(self):
        for outcome in ('unknown','rejected'):
            self.setUp();self.outcome=outcome
            self.assertEqual(self.send(),'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED')
            self.assertEqual(self.calls,[('media',True)])
            self.assertEqual(self.db.rows[('IMAGE','UPLOAD')][0],outcome.upper())
            self.assertEqual(self.send(),'V6_WELCOME_ALREADY_ATTEMPTED_OR_DENIED')
            self.assertEqual(len(self.calls),1)
    def test_no_first_click_paired_text_or_active_run_means_no_claim_or_http(self):
        for field in ('selected','paired','allowed'):
            self.setUp();setattr(self.db,field,False)
            self.assertEqual(self.send(),'V6_WELCOME_ALREADY_ATTEMPTED_OR_DENIED')
            self.assertEqual(self.db.rows,{})
            self.assertEqual(self.calls,[])
    def test_revocation_during_meta_read_cannot_reach_upload(self):
        def revoke(**kw):self.authorized=False;return True
        self.wire.line.verify=revoke
        self.assertEqual(self.send(),'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED')
        self.assertEqual(self.calls,[])
        self.assertEqual(self.db.rows[('IMAGE','UPLOAD')][0],'ATTEMPTED')
    def test_missing_migration_or_overbroad_acl_denies_without_claim(self):
        self.db.acl=False
        self.assertEqual(self.send(),'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED')
        self.assertEqual(self.db.rows,{})
        self.assertEqual(self.calls,[])
    def test_disabled_and_tampered_asset_have_no_provider_effects(self):
        self.store.enabled=False
        self.assertEqual(self.send(),'V6_WELCOME_DISABLED')
        self.store.enabled=True
        self.assertEqual(self.send((WelcomeAsset('IMAGE',b'bad'),self.assets[1])),
            'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED')
        self.assertEqual(self.db.rows,{})
        self.assertEqual(self.calls,[])
    def test_unknown_commit_before_upload_does_not_retry(self):
        self.db.commit_unknown=True
        self.assertEqual(self.send(),'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED')
        self.assertEqual(self.calls,[])


if __name__=='__main__':unittest.main()
