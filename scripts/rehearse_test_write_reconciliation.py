"""Native PG18 existing-authority reconciliation, fictitious identities only."""
import hashlib,json,unittest
from datetime import timedelta
from unittest.mock import patch
import rehearse_test_write_scope_integrated as integrated
from reconcile_test_write_scope import stage_reconciliation
from nexus_adaptacao.google_approved_service_config_pg import _canonical,_instant

acl=integrated.acl
coordinator=integrated.coordinator
loader=integrated.loader


class Reconciliation(integrated.Integrated):
    def existing_expired(self,advance_configuration=True):
        with acl.owner() as con:self.stage(con)
        with acl.owner() as con:
            expired=con.execute("SELECT clock_timestamp()-interval '1 minute'").fetchone()[0]
            con.execute('UPDATE nexus_google_write_policy_v1.policies SET valid_until=%s',(expired,))
            con.execute('UPDATE nexus_operator_pilot_scope_v1.scopes SET valid_until=%s',(expired,))
            if advance_configuration:
                row=con.execute('SELECT revision,key_id,nonce,ciphertext FROM nexus_approved_service_config_v1.revisions').fetchone()
                store=integrated.base.PostgresOperatorLoginStore(lambda:None,self.cipher,index_key=self.index)
                body=store._open('approved-service-config-v1',self.ch,row[1:])
                body.update(revision=row[0]+1,supersedes_revision=row[0])
                raw=_canonical(body).encode();digest=hashlib.sha256(raw).digest()
                con.execute('INSERT INTO nexus_approved_service_config_v1.revisions VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(self.ch,body['revision'],body['source_ref'],digest,self.args['approved'].content.effective_from,self.args['approved'].content.valid_until,self.args['approved'].approved_at,row[0],*self.cipher.seal('approved-service-config-v1',self.ch,raw)))
                con.execute('UPDATE nexus_approved_service_config_v1.heads SET revision=%s WHERE binding_hash=%s',(body['revision'],self.ch))
        with acl.owner() as con:self.args=loader.authenticated_inputs(con.cursor(),cipher=self.cipher,index=self.index,fields=self.fields)

    def reconcile(self,con):
        return coordinator.execute_once(con,cipher=self.cipher,index=self.index,fields=self.fields,authorization_profile='twenty-four-hour-v1',reconcile_existing=True)

    def test_reconcile_existing_expired_scope_and_new_config_once(self):
        self.existing_expired()
        before=self.state()
        with acl.owner() as con:r=self.reconcile(con)
        self.assertEqual(r['status'],'WRITE_SCOPE_RECONCILED_POSTCOMMIT_VERIFIED',r)
        self.assertGreater(self.state()[0][0][0],before[0][0][0])
        self.assertEqual(self.state()[1],(1,))
        with acl.owner() as con:
            data=loader.authenticated_inputs(con.cursor(),cipher=self.cipher,index=self.index,fields=self.fields)
            self.assertEqual(data['policy'].valid_until,min(data['session_expires_at'],data['approved'].content.valid_until))
            self.assertEqual(con.execute('SELECT count(*) FROM nexus_approved_service_config_v1.revisions').fetchone(),(2,))
        with acl.owner() as con:again=self.reconcile(con)
        self.assertEqual(again['status'],'REFUSED_BEFORE_COMMIT')

    def test_reconcile_revocation_disabled_actions_and_session_refused(self):
        self.existing_expired()
        for mutation in ('UPDATE nexus_operator_pilot_scope_v1.scopes SET revoked=true',
            'UPDATE nexus_operator_pilot_scope_v1.scopes SET enabled=false',
            'UPDATE nexus_google_write_policy_v1.policies SET revoked=true',
            'UPDATE nexus_google_write_policy_v1.policies SET cancel_authorized=false',
            'UPDATE nexus_operator_v1.sessions SET revoked=true'):
            with self.subTest(mutation=mutation),acl.owner() as con:
                con.execute(mutation)
                inputs=loader.authenticated_inputs(con.cursor(),cipher=self.cipher,index=self.index,fields=self.fields) if 'sessions' not in mutation else None
                if inputs:
                    with self.assertRaises((PermissionError,ValueError)):
                        stage_reconciliation(con.cursor(),cipher=self.cipher,index=self.index,**inputs)
                else:
                    with self.assertRaises(PermissionError):loader.authenticated_inputs(con.cursor(),cipher=self.cipher,index=self.index,fields=self.fields)
                con.rollback()

    def test_reconcile_wrong_envelope_refused_without_writes(self):
        self.existing_expired()
        with acl.owner() as con:con.execute("UPDATE nexus_operator_pilot_scope_v1.scopes SET ciphertext=decode('00','hex')")
        before=self.state()
        with acl.owner() as con:r=self.reconcile(con)
        self.assertEqual(r['status'],'REFUSED_BEFORE_COMMIT');self.assertEqual(self.state(),before)

    def test_reconcile_stage_rollback_preserves_both_expired_rows(self):
        self.existing_expired();before=self.state()
        with acl.owner() as con:
            stage_reconciliation(con.cursor(),cipher=self.cipher,index=self.index,**self.args)
            con.rollback()
        self.assertEqual(self.state(),before)

    def test_reconcile_uncertain_commit_check_never_retries(self):
        self.existing_expired();original=coordinator.verify_result;calls=[]
        def verify(*a,**kw):
            calls.append(1)
            if len(calls)==2:raise RuntimeError('synthetic late verification failure')
            return original(*a,**kw)
        with patch.object(coordinator,'verify_result',verify),acl.owner() as con:r=self.reconcile(con)
        self.assertEqual(r['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY');self.assertEqual(len(calls),2)


def run():
    r=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Reconciliation))
    print('EXISTING_WRITE_SCOPE_RECONCILIATION_RESULT '+json.dumps(dict(tests=r.testsRun,failures=len(r.failures),errors=len(r.errors),connected_execution=False)))
    return 0 if r.wasSuccessful() else 1
