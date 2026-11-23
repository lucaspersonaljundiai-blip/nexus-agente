from dataclasses import replace
from datetime import datetime,timezone,timedelta
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_v6_private_pilot_runtime import config_data
from scripts.v6_private_pilot_config import SoloPilotConfig
import scripts.v7_private_provision as provision
import scripts.v7_private_driver as driver
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import StoredWriteCredentialSnapshot


class ControlDB:
    def __init__(self,config,binding):
        self.config,self.binding=config,binding;self.now=config.opens_at
        self.queries=[];self.commits=0;self.rollbacks=0;self.history=False;self.pending=False
        self.revision=4;self.commit_unknown=False;self.provision=True
        self.admission_flags=None;self.admission_params=None
        self.media_table=False;self.media_pending=False
    def cursor(self):return self
    def __enter__(self):return self
    def __exit__(self,kind,*args):
        # Cursor/connection are the same fixture; explicit provision commits
        # are tested separately from stop's connection context.
        return False
    def close(self):pass
    def commit(self):
        self.commits+=1
        if self.commit_unknown:raise OSError('unknown commit')
    def rollback(self):self.rollbacks+=1
    def execute(self,q,p=()):
        self.queries.append(q);self.result=None
        if q.startswith('LOCK '):return
        if q.startswith('SELECT to_regclass'):self.result=('nexus_v6_test.media_attempts',) if self.media_table else (None,)
        elif q.startswith('SELECT clock_timestamp'):
            self.admission_params=p
            self.result=(self.now,*(self.admission_flags or (self.history,False,False,False,False,False,False)))
        elif q.startswith('SELECT revision,valid_until'):
            self.result=(self.revision,self.now+timedelta(hours=3),True,True,False,False,False,False,False,False,'key',b'n'*12,b'cipher')
        elif q.startswith('UPDATE nexus_v6_google_write_policy_v1'):
            self.result=(self.revision+1,)
        elif q.startswith('SELECT opens_at'):
            c=self.config;self.result=(c.opens_at,c.closes_at,c.authority_until,'RUNNING')
        elif q.startswith('SELECT revision,create_authorized'):self.result=(self.revision,True)
        elif q.startswith('SELECT EXISTS'):
            self.result=(self.media_pending if 'FROM nexus_v6_test.media_attempts' in q else self.pending,)
    def fetchone(self):return self.result


class V7ControlTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc);self.data=config_data(self.now);self.data['run_id']='nia-v6-v7-control-ci'
        self.c=SoloPilotConfig.parse(json.dumps(self.data),now=self.now)
        self.b={k:k for k in provision.FIELDS};self.b['calendar_id']='calendar-ci'
        self.credential=StoredWriteCredentialSnapshot(self.b['operator_id'],self.b['clinic_id'],self.b['calendar_id'],self.b['google_account'],
            'ref-ci','t'*48,self.now+timedelta(hours=1),WRITE_SCOPES)
        self.payload=self.b|dict(credential_ref='ref-ci',policy_ref=provision.REFERENCE,consent_ref=provision.REFERENCE)
        self.db=ControlDB(self.c,self.b)
        self.env={'NEXUS_V6_PRIVATE_PILOT_APPROVED':'YES','RENDER_SERVICE_ID':provision.WORKER,
            'NEXUS_V6_PILOT_CONFIG_JSON':json.dumps(self.data),'NEXUS_V6_PRIVATE_DATABASE_URL':'private-dsn',
            'NEXUS_V6_META_ACCESS_TOKEN':'token'}
        self.vault=SimpleNamespace(_load_access_binding=lambda *args:self.credential)
        self.line_ok=True;self.metadata_ok=True;self.calls=[]
    def execute(self):
        def line(*args,**kw):self.calls.append('line');return self.line_ok
        def metadata(*args,**kw):
            self.calls.append('metadata')
            if not self.metadata_ok:raise PermissionError()
        with patch.object(provision,'configuration',return_value=(self.b,(b'a'*32,b'b'*32))),\
             patch.object(provision,'PostgresWriteCredentialVault',return_value=self.vault),\
             patch.object(provision,'EnvelopeCipher',return_value=SimpleNamespace(open=lambda *a:json.dumps(self.payload).encode())),\
             patch.object(provision,'V6ExclusiveMetaLine',return_value=SimpleNamespace(verify=line)),\
             patch.object(provision,'verify_calendar_metadata',side_effect=metadata),\
             patch.object(provision,'enrollment_payload',return_value=(b'l'*32,None)),\
             patch.object(provision,'owner_connection',return_value=self.db):
            self.receipt={}
            return provision.provision_once(self.env,clock=lambda:self.now,receipt=self.receipt)
    def test_prepare_requires_provider_proofs_before_ready_and_no_start(self):
        self.assertEqual(self.execute(),'V7_PILOT_READY_COMMIT_ACK_NO_START')
        self.assertEqual(self.calls,['line','metadata']);self.assertEqual(self.db.commits,1)
        self.assertEqual(self.receipt,{'policy_revision':5})
        sql=' '.join(self.db.queries)
        self.assertIn("'READY',FALSE,TRUE,TRUE",sql)
        self.assertNotIn("fence_state='RUNNING'",sql);self.assertNotIn('GRANT ',sql);self.assertNotIn('CREATE TABLE',sql)
    def test_no_meta_or_wrong_calendar_cannot_grant_create(self):
        self.line_ok=False
        self.assertEqual(self.execute(),'V7_PILOT_PROVISION_DENIED_META_LINE_NO_START')
        self.assertEqual(self.db.queries,[])
        self.line_ok=True;self.metadata_ok=False
        self.assertEqual(self.execute(),'V7_PILOT_PROVISION_DENIED_CALENDAR_METADATA_NO_START')
        self.assertEqual(self.db.queries,[])
    def test_existing_runtime_history_or_foreign_policy_blocks_mutation(self):
        self.db.history=True
        self.assertEqual(self.execute(),'V7_PILOT_PROVISION_DENIED_RUN_UNUSED_NO_START')
        self.assertFalse(any(q.startswith(('UPDATE','INSERT')) for q in self.db.queries))
        self.db.history=False;self.db.queries=[];self.payload['clinic_id']='foreign'
        self.assertEqual(self.execute(),'V7_PILOT_PROVISION_DENIED_POLICY_NO_START')
        self.assertFalse(any(q.startswith(('UPDATE','INSERT')) for q in self.db.queries))
    def test_unknown_commit_produces_no_start_receipt(self):
        self.db.commit_unknown=True
        self.assertEqual(self.execute(),'V7_PILOT_PROVISION_UNKNOWN_NO_RETRY')
        self.assertEqual(self.receipt,{})

    def test_new_run_preserves_closed_history_but_all_uncertainty_blocks(self):
        self.assertEqual(self.execute(),'V7_PILOT_READY_COMMIT_ACK_NO_START')
        admission=next(q for q in self.db.queries if q.startswith('SELECT clock_timestamp'))
        self.assertIn("OR run_id=%s",admission)
        self.assertIn("leases WHERE state='ACTIVE'",admission)
        self.assertIn("outbound_attempts WHERE state IN ('ATTEMPTED','UNKNOWN')",admission)
        self.assertEqual(self.db.admission_params,(self.c.run_id,self.c.run_id))
        self.assertNotIn('DELETE ', ' '.join(self.db.queries))
        for flag in range(7):
            self.db.queries=[];flags=[False]*7;flags[flag]=True
            self.db.admission_flags=tuple(flags)
            self.assertEqual(self.execute(),'V7_PILOT_PROVISION_DENIED_RUN_UNUSED_NO_START')
            self.assertFalse(any(q.startswith(('UPDATE','INSERT')) for q in self.db.queries))
    def stop(self,revision):
        with patch.object(driver,'enrollment_payload',return_value=(b'l'*32,None)),\
             patch.object(driver,'owner_connection',return_value=self.db):
            return driver.stop_once(self.env,self.c,self.b,policy_revision=revision)
    def test_stop_does_not_adopt_new_policy_revision_or_claim_unknown_is_closed(self):
        self.assertEqual(self.stop(3),'V7_RUN_HELD_POLICY_CHANGED_REVIEW')
        self.assertFalse(any('SET create_authorized=FALSE' in q for q in self.db.queries))
        self.db.queries=[];self.db.pending=True
        self.assertEqual(self.stop(4),'V7_RUN_HELD_RECONCILIATION_REQUIRED')
        self.assertFalse(any("fence_state='CLOSED'" in q for q in self.db.queries))
    def test_known_stop_disables_only_its_create_policy_and_closes_bound_run(self):
        self.assertEqual(self.stop(4),'V7_RUN_CLOSED_CREATE_DISABLED')
        self.assertTrue(any('SET create_authorized=FALSE' in q for q in self.db.queries))
        self.assertTrue(any("fence_state='CLOSED'" in q for q in self.db.queries))

    def test_unknown_media_keeps_hold_and_blocks_new_prepare_without_deleting_history(self):
        self.db.media_table=True;self.db.media_pending=True
        self.assertEqual(self.stop(4),'V7_RUN_HELD_RECONCILIATION_REQUIRED')
        self.assertTrue(any('SET create_authorized=FALSE' in q for q in self.db.queries))
        self.assertFalse(any("fence_state='CLOSED'" in q for q in self.db.queries))
        self.db.queries=[]
        self.assertEqual(self.execute(),'V7_PILOT_PROVISION_DENIED_RUN_UNUSED_NO_START')
        self.assertFalse(any(q.startswith(('UPDATE','INSERT','DELETE')) for q in self.db.queries))

    def test_known_media_history_does_not_block_known_close(self):
        self.db.media_table=True
        self.assertEqual(self.stop(4),'V7_RUN_CLOSED_CREATE_DISABLED')


if __name__=='__main__':unittest.main()
