"""Synthetic supervision tests. No Render, database or provider access."""
import hashlib,json,os,tempfile,unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch
import supervised_local as local
import supervised_phases as phases
import test_transaction_guard as tf


class Tests(unittest.TestCase):
    setUp=tf.Tests.setUp
    build=tf.Tests.build
    def build_session(self):
        conn,adapter=self.build()
        checks=local.LocalChecks(master=40,worker=41,master_cmd_sha='a'*64,worker_cmd_sha='b'*64,
            instance='fixture-instance',service='fixture-service',source_root=Path('.'),port=10000)
        self.stack.enter_context(patch.object(checks,'check',return_value=None))
        adapter.__class__=phases.SupervisedAdapter;adapter.guard=checks
        self.stack.enter_context(patch.object(phases,'journals_empty'))
        return phases.SupervisedPhases(adapter,conn,{'NEXUS_GOOGLE_CLIENT_ID':'fixture'}),conn,checks

    def test_manual_phases_preserve_original_policy_no_auto_resume(self):
        s,c,_=self.build_session()
        self.assertEqual(s.phase('inspect'),'INSPECTED_SELECT_ONLY')
        self.assertEqual(c.commits,0)
        self.assertIn('DISABLED',s.phase('disable-create'))
        self.assertFalse(c.policy.create_authorized)
        for kind in ('read','write'):self.assertIn('NO_EXCHANGE',s.phase('renew-'+kind))
        self.assertEqual(s.phase('readback'),'RECONCILED_FRESH_READ_WRITE')
        self.assertIn('SERVICE_STAYS_BLOCKED',s.restore())
        self.assertEqual(c.commits,2)
        self.assertEqual(s.original.decoded_policy.consent_ref,s.disabled.decoded_policy.consent_ref)

    def test_external_supervision_is_not_a_drainguard(self):
        from policy_adapter import DrainGuard
        from private_ports import PrivateMaintenancePorts
        s,c,checks=self.build_session()
        self.assertNotIsInstance(checks,DrainGuard)
        with self.assertRaises(TypeError):PrivateMaintenancePorts(adapter=s.a,connection=c,fence=checks,env=s.env)

    def test_restore_without_both_profiles_and_readback_denied(self):
        s,c,_=self.build_session();s.phase('inspect');s.phase('disable-create')
        with self.assertRaises(PermissionError):s.restore()
        self.assertFalse(c.policy.create_authorized);self.assertTrue(s.failed)

    def test_local_drift_after_disable_prevents_further_phases(self):
        s,c,checks=self.build_session();s.phase('inspect');s.phase('disable-create')
        checks.check.side_effect=PermissionError('process replaced')
        with self.assertRaises(PermissionError):s.phase('renew-read')
        self.assertEqual(c.commits,1);self.assertTrue(s.failed)

    def test_provider_unknown_never_restores_or_retries(self):
        s,c,_=self.build_session();s.phase('inspect');s.phase('disable-create')
        # Preserve the real capture path; synthesize an expired write credential.
        previous=s.a.vault._decode_fields
        s.a.vault._decode_fields=lambda *args:(*previous(*args)[:2],c.now-timedelta(minutes=1))
        with patch.object(phases.renew_write_once,'run',return_value='PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY') as run:
            self.assertIn('UNCERTAIN',s.phase('renew-write'))
            with self.assertRaises(PermissionError):s.phase('renew-write')
            with self.assertRaises(PermissionError):s.restore()
            self.assertEqual(run.call_count,1)
        self.assertFalse(c.policy.create_authorized)

    def test_any_journal_row_blocks_and_uses_select_only(self):
        conn=Mock();conn.autocommit=False;conn.closed=False
        conn.info.transaction_status=tf.fixtures.TransactionStatus.IDLE
        from unittest.mock import MagicMock
        conn.cursor=MagicMock();cur=conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=(False,)
        with self.assertRaises(PermissionError):phases.journals_empty(conn,'fixture')
        self.assertTrue(all(c.args[0].startswith('SELECT ') for c in cur.execute.call_args_list))
        conn.commit.assert_not_called();conn.rollback.assert_called_once()


class LocalTests(unittest.TestCase):
    def test_real_proc_reader_checks_gate_mount_parent_and_starttime(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);source=root/'source';source.mkdir()
            cmd=b'gunicorn: master [nexus_adaptacao.operator_supervisor_wsgi:application]\0'
            sha=hashlib.sha256(cmd).hexdigest()
            checks=local.LocalChecks(master=40,worker=41,master_cmd_sha=sha,worker_cmd_sha=sha,
                instance='instance',service='service',source_root=source,port=10000,proc=root)
            proc=root/'41';proc.mkdir()
            fields=['S','40']+['0']*17+['12345']
            (proc/'stat').write_text('41 (gunicorn) '+' '.join(fields))
            (proc/'cmdline').write_bytes(cmd)
            def env(gate):
                (proc/'environ').write_bytes(('NEXUS_OPERATOR_SUPERVISOR_ENABLED='+gate+'\0RENDER_GIT_COMMIT='+local.SHA+
                    '\0RENDER_INSTANCE_ID=instance\0RENDER_SERVICE_ID=service\0').encode())
            env('0')
            # Windows cannot create symlinks without privileges; use an actual
            # directory as the synthetic resolved cwd. Production uses /proc.
            (proc/'cwd').mkdir();checks.source_root=(proc/'cwd').resolve()
            self.assertEqual(checks._process(41)[:3],(41,40,12345))
            env('1')
            with self.assertRaises(PermissionError):checks._process(41)
            env('0');(proc/'cmdline').write_bytes(b'unexpected')
            with self.assertRaises(PermissionError):checks._process(41)

    def test_local_check_rejects_missing_process(self):
        checks=local.LocalChecks(master=40,worker=41,master_cmd_sha='a'*64,worker_cmd_sha='b'*64,
            instance='fixture',service='service',source_root=Path('.'),port=10000)
        with patch.dict(os.environ,{local.GATE:'0'}),patch.object(checks,'_process',side_effect=PermissionError('gone')):
            with self.assertRaises(PermissionError):checks.check()

    def test_routes_require_exact_failclosed_responses(self):
        checks=local.LocalChecks(master=40,worker=41,master_cmd_sha='a'*64,worker_cmd_sha='b'*64,
            instance='fixture',service='service',source_root=Path('.'),port=10000)
        def response(code,body):return Mock(status=code,read=Mock(return_value=json.dumps(body).encode()))
        with patch.object(local.http.client,'HTTPConnection') as connect:
            connect.return_value.getresponse.side_effect=[response(200,{'alive':True,'production_ready':False}),
                response(503,{'error':'supervisor_unavailable'}),response(503,{'error':'supervisor_unavailable'})]
            checks._routes()
            self.assertEqual(connect.return_value.request.call_args_list[0].args,('GET','/healthz'))
            connect.return_value.getresponse.side_effect=[response(200,{'alive':True,'production_ready':True})]
            with self.assertRaises(PermissionError):checks._routes()

    def test_current_inventory_manifest_and_restart_checks(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);proc=root/'proc';proc.mkdir();source=root/'source';source.mkdir()
            (source/'fixture.py').write_bytes(b'fixture')
            for pid in (40,41):
                (proc/str(pid)).mkdir();(proc/str(pid)/'cmdline').write_bytes(b'gunicorn')
                (proc/str(pid)/'comm').write_text('gunicorn')
            checks=local.LocalChecks(master=40,worker=41,master_cmd_sha='a'*64,worker_cmd_sha='b'*64,
                instance='fixture',service='service',source_root=source,port=10000,proc=proc)
            manifest={'commit':local.SHA,'files':{'fixture.py':hashlib.sha256(b'fixture').hexdigest()}}
            with patch.dict(os.environ,{local.GATE:'0'}),patch.object(local,'Path') as paths, \
                 patch.object(checks,'_process',side_effect=lambda pid:(pid,40 if pid==41 else 1,123,str(source))), \
                 patch.object(checks,'_routes'):
                paths.return_value.with_name.return_value.read_text.return_value=json.dumps(manifest)
                self.assertIsNone(checks.check())
                checks.initial=((40,1,999,str(source)),(41,40,123,str(source)))
                with self.assertRaises(PermissionError):checks.check()
                checks.initial=None;(source/'fixture.py').write_bytes(b'tampered')
                with self.assertRaises(PermissionError):checks.check()
                (source/'fixture.py').write_bytes(b'fixture')
                (proc/'42').mkdir();(proc/'42'/'cmdline').write_bytes(b'gunicorn')
                (proc/'42'/'comm').write_text('gunicorn')
                with self.assertRaises(PermissionError):checks.check()

    def test_render_wrapper_requires_exact_identity_and_ancestry(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            cmd=b'bash\0-c\0exec gunicorn nexus_adaptacao.operator_supervisor_wsgi:application\0'
            checks=local.LocalChecks(master=40,worker=41,master_cmd_sha='a'*64,worker_cmd_sha='b'*64,
                instance='fixture',service='service',source_root=root,port=10000,proc=root,
                launcher_cmd_sha=hashlib.sha256(cmd).hexdigest(),launcher_starttime=100,
                launcher_exe='/usr/bin/bash')
            def stat(start):return '1 (bash) '+' '.join(['S','0']+['0']*17+[str(start)])
            wrapper=root/'1';wrapper.mkdir()
            (wrapper/'stat').write_text(stat(100));(wrapper/'comm').write_text('bash')
            (wrapper/'cmdline').write_bytes(cmd)
            for pid in (40,41):
                path=root/str(pid);path.mkdir()
                (path/'comm').write_text('gunicorn');(path/'cmdline').write_bytes(b'gunicorn')
            identities=((40,1,101,'cwd'),(41,40,102,'cwd'))
            with patch.object(local.os,'readlink',return_value='/usr/bin/bash'):
                self.assertEqual(checks._inventory(identities)[:3],(1,0,100))
                with self.assertRaises(PermissionError):checks._inventory(((40,2,101,'cwd'),identities[1]))
                (wrapper/'cmdline').write_bytes(cmd+b'changed')
                with self.assertRaises(PermissionError):checks._inventory(identities)
                (wrapper/'cmdline').write_bytes(cmd);(wrapper/'stat').write_text(stat(101))
                with self.assertRaises(PermissionError):checks._inventory(identities)
                (wrapper/'stat').write_text(stat(100));(wrapper/'comm').write_text('python')
                with self.assertRaises(PermissionError):checks._inventory(identities)
                (wrapper/'comm').write_text('bash')
                extra=root/'42';extra.mkdir();(extra/'comm').write_text('gunicorn')
                (extra/'cmdline').write_bytes(b'python')
                with self.assertRaises(PermissionError):checks._inventory(identities)
                (extra/'comm').write_text('python');(extra/'cmdline').write_bytes(b'python\0-c\0print("gunicorn")')
                with self.assertRaises(PermissionError):checks._inventory(identities)
            with patch.object(local.os,'readlink',return_value='/other/bash'):
                with self.assertRaises(PermissionError):checks._launcher(identities[0])

    def test_launcher_parameters_are_all_or_nothing(self):
        with self.assertRaises(PermissionError):local.LocalChecks(master=40,worker=41,
            master_cmd_sha='a'*64,worker_cmd_sha='b'*64,instance='fixture',service='service',
            source_root=Path('.'),port=10000,launcher_cmd_sha='c'*64)


if __name__=='__main__':unittest.main()
