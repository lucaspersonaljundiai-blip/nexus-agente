"""Real runtime/journal/candidate/HTTP adapter, SQLite and fake HTTPS peer.
NOT PostgreSQL CHECK/ACL/concurrency or protected participant integration proof.
"""
from pathlib import Path
import sys,unittest,json,sqlite3
from contextlib import contextmanager
from unittest.mock import patch
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'nexus_integrado'),str(ROOT/'nexus_integrado/tests')]
import test_family_calendar_write_pg as journal_fixture
from nexus_adaptacao.family_calendar_provider_pg import FamilyCalendarProviderPG
from family_runtime import FamilyRuntime

class RuntimeChain(unittest.TestCase):
    def setUp(self):
        self.f=journal_fixture.JournalTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f
        # Existing SQLite fixture is explicitly not the PG schema. Add state
        # transition checks so this test cannot silently allow premature applied.
        with sqlite3.connect(f.store.path) as db:
            db.executescript('''CREATE TRIGGER checked_journal_update BEFORE UPDATE ON nexus_family_calendar_writes
              WHEN NEW.state NOT IN ('staged','attempted','unknown','applied','conflict','rejected')
              OR (NEW.state='applied' AND (NEW.event_id IS NULL OR NEW.etag IS NULL))
              OR (NEW.state<>'staged' AND (NEW.attempted_at IS NULL OR NEW.revision<=0))
              BEGIN SELECT RAISE(ABORT,'journal state constraint'); END;''')
        self.begins=0
        @contextmanager
        def authority(binding):
            with f.store.authority(binding) as check:
                original_begin=check.begin
                def begin(cur):
                    self.begins+=1
                    original_begin(cur)
                check.begin=begin
                yield check
        provider=FamilyCalendarProviderPG(f.store.connect,None,None,enabled=True)
        provider.write_authority=authority  # Explicit test authority, not production custody.
        self.runtime=FamilyRuntime(provider=provider,grant_for_binding=lambda b:f.grant,
            clock=lambda:f.now,ingest_options=dict(clinic_id='clinic',digest_key=b'x'*32,
            test_phone_number_id='12345',dsn='postgresql://unused',offer_ttl_seconds=300),
            app_secret=b'y'*32,clinic_phone_ids={'clinic':'12345'},enabled=True)
        class HTTPS:
            def __init__(self,*a,**k):pass
            def set_debuglevel(self,v):pass
            def request(self,method,target,body=None,headers=None):
                self.method=method;f.calls.append(method)
                if method=='POST':
                    assert f.state()[0]=='attempted' and f.store.claim_commits>0
                    assert f.outbox()==('none','')
                    f.provider_event=json.loads(body);f.provider_event['etag']='"v1"'
                    if f.fail_write=='timeout':raise TimeoutError()
            def getresponse(self):
                class Response:
                    status=201 if self.method=='POST' else (200 if f.provider_event and not f.hide_event else 404)
                    def read(self,limit):return json.dumps(f.provider_event).encode()
                return Response()
            def close(self):pass
        p=patch('http.client.HTTPSConnection',HTTPS);p.start();self.addCleanup(p.stop)
        self.runtime.journal.prepare(f.binding)
    def test_claim_then_real_candidate_transport_then_applied_outbox(self):
        p=self.runtime.process('operation')['calendar']
        self.assertEqual((p.state,p.persisted,p.confirmation_queued),('applied',True,True))
        self.assertEqual(self.f.calls,['GET','POST']);self.assertEqual(self.f.outbox()[0],'queued')
        self.assertGreater(self.begins,2)
    def test_uncertain_claim_never_calls_calendar(self):
        self.f.store.fail_claim='after'
        p=self.runtime.process('operation')['calendar']
        self.assertFalse(p.persisted);self.assertEqual([],self.f.calls)
        self.assertEqual(self.f.outbox(),('none',''))
    def test_timeout_then_reconcile_get_only(self):
        self.f.fail_write='timeout'
        self.f.hide_event=True
        self.assertEqual('unknown',self.runtime.process('operation')['calendar'].state)
        self.assertEqual(self.f.outbox(),('none',''))
        before=len(self.f.calls)
        self.f.hide_event=False
        self.assertEqual('applied',self.runtime.process('operation')['calendar'].state)
        self.assertEqual(['GET'],self.f.calls[before:])

if __name__=='__main__':unittest.main()
