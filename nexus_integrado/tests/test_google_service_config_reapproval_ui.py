"""Offline exact-revision UI and existing store transaction contracts; no DB/network."""
import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
import test_google_service_config_approval_ui as baseline
from test_google_service_config_approval_ui import NOW, ORIGIN
from nexus_adaptacao import google_service_config_approval_ui as ui
from nexus_adaptacao.google_approved_service_config_pg import ApprovedServiceConfigUnavailable

class ReplacementTests(baseline.Tests):
    def replace_app(self, revision=1):
        self.app=ui.ServiceConfigApprovalUI(store=self.store,origin=ORIGIN,binding=self.binding,
            content=self.content,guard=self.guard,enabled=True,expected_current_revision=revision)
    def test_replacement_page_displays_expected_revision_without_approval(self):
        self.replace_app(23)
        out,body,_=self.call()
        self.assertEqual(out['status'],200)
        self.assertIn('revisão esperada 23'.encode(),body)
        self.assertIn(b'2026-10-29T12:00:00-03:00',body)
        self.approve.assert_not_called()
    def test_replacement_passes_server_revision_only(self):
        self.replace_app(23)
        out,_,e=self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=self.context.csrf_token,
                          HTTP_X_EXPECTED_CURRENT_REVISION='999')
        self.assertEqual(out['status'],200)
        self.approve.assert_called_once_with(e,self.content,expected_current_revision=23)
    def test_revision_is_bound_to_browser_proposal(self):
        first=self.app._proposal_digest
        self.replace_app(1);second=self.app._proposal_digest
        self.replace_app(2)
        self.assertNotEqual(first,second)
        self.assertNotEqual(second,self.app._proposal_digest)
        for old in (first,second):
            self.assertEqual(self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=self.context.csrf_token,
                HTTP_X_NEXUS_CONFIG_PROPOSAL=old)[0]['status'],409)
        self.approve.assert_not_called()
    def test_revision_strict_and_factory_preserves_first_only(self):
        self.assertIsNone(ui.proposal_revision(self.env[ui.PROPOSAL_SETTING]))
        raw=json.loads(self.env[ui.PROPOSAL_SETTING])
        for bad in (None,True,False,0,-1,1.0,'1',9223372036854775808):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                ui.proposal_content(json.dumps(raw|{'expected_current_revision':bad}))
        self.env[ui.PROPOSAL_SETTING]=json.dumps(raw|{'expected_current_revision':23})
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service') as connect:
            app=ui.build_service_config_approval_application(self.env,guard=self.guard)
            self.assertEqual(app._expected_current_revision,23)
            self.assertEqual(app._content,self.content)
            connect.assert_not_called()
    def test_replacement_expired_grant_rejected(self):
        self.replace_app()
        self.authority.valid_until=NOW
        self.assertEqual(self.call(ui.PAGE+'/approve','POST',HTTP_X_CSRF_TOKEN=self.context.csrf_token)[0]['status'],503)
        self.approve.assert_not_called()
    def test_replacement_still_rejects_csrf_and_expired_session(self):
        self.replace_app()
        self.test_csrf_origin_query_body_method_rejected_before_approve()
        self.test_foreign_or_expired_session_never_approves()
    def test_replacement_uncertain_result_not_retried(self):
        self.replace_app()
        self.test_unknown_approval_outcome_sanitized_no_retry()

class StoreReplacementTests(baseline.Tests):
    def exercise(self,head,expected,*,commit_uncertain=False):
        # Real approve(), fake only transaction edges; existing encryption exercised.
        self.store.approve=ui.GoogleApprovedServiceConfigStore.approve.__get__(self.store)
        binding=dict(clinic_id=self.binding[1],calendar_id=self.binding[2],service_id=self.content.service_id,
            professional_id=self.content.professional_id,unit_id=self.content.unit_id)
        authority=SimpleNamespace(operator_id=self.binding[0],subject=self.binding[3],grant_ref='fixture',revision=4)
        self.auth.return_value=(self.context,authority,binding,b'x'*32)
        cur=Mock();cur.fetchone.side_effect=[head,(7,),(7,)]
        @contextmanager
        def tx():
            yield cur
            if commit_uncertain:raise RuntimeError('uncertain commit fixture')
        with patch.object(self.store._store,'_tx',tx),patch.object(self.store,'_lock_grant',return_value=NOW),\
             patch.object(self.store,'_finish_check',return_value=NOW),patch.object(self.store,'_load',return_value=SimpleNamespace(revision=7)) as read:
            try:
                result=self.store.approve({},self.content,expected_current_revision=expected)
            except ApprovedServiceConfigUnavailable:
                return None,cur,read
            return result,cur,read
    def test_real_store_first_and_replacement(self):
        for head,expected in ((None,None),(('existing-source',1,None,None),1)):
            result,cur,read=self.exercise(head,expected)
            self.assertEqual(result.revision,7);read.assert_called_once()
            sql=[x.args[0] for x in cur.execute.call_args_list]
            self.assertTrue(any('INSERT INTO nexus_approved_service_config_v1.revisions' in x for x in sql))
            insert=next(x for x in cur.execute.call_args_list if 'INSERT INTO nexus_approved_service_config_v1.revisions' in x.args[0])
            self.assertEqual(insert.args[1][7],expected)
            if expected:self.assertEqual(insert.args[1][2],'existing-source')
    def test_real_store_stale_revoked_and_first_on_existing_fail_before_write(self):
        for head,expected in ((('source',2,None,None),1),(('source',1,NOW,'revoked'),1),
                              (('source',1,None,None),None),(None,1)):
            result,cur,read=self.exercise(head,expected)
            self.assertIsNone(result);read.assert_not_called()
            self.assertFalse(any(x.args[0].lstrip().startswith(('INSERT','UPDATE')) for x in cur.execute.call_args_list))
    def test_real_store_commit_uncertain_never_retries(self):
        result,cur,read=self.exercise(('source',1,None,None),1,commit_uncertain=True)
        self.assertIsNone(result);read.assert_not_called()
        self.assertEqual(sum('INSERT INTO nexus_approved_service_config_v1.revisions' in x.args[0] for x in cur.execute.call_args_list),1)
