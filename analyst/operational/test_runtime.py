"""Essential local persistence/process checks; no provider or test backend imports."""
from contextlib import closing, redirect_stdout
from dataclasses import asdict
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from analyst.command_contract import AnalystCommand
from analyst.operational import runtime
from analyst.operational.storage import Store, initialize
from link.worker_contract import ContractError
from skynet.operational_worker import ANALYST, WORKER, policy_task


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'runtime.sqlite'
        self.command_file = Path(self.tmp.name) / 'command.json'
        now = int(time.time())
        self.body = asdict(AnalystCommand('request-1','conversation-1',ANALYST,WORKER,
                                         policy_task('request-1'),now,now+120))
        self.command_file.write_text(json.dumps(self.body))

    def cli(self, action, *options):
        result = subprocess.run([sys.executable,'-B','-m','analyst.operational.runtime',
                                 action,'--db',str(self.db),*options],
                                capture_output=True,text=True,timeout=20)
        self.assertEqual(result.stderr, '')
        return result.returncode, json.loads(result.stdout)

    def test_roundtrip_status_after_exit_and_replay(self):
        self.assertEqual(self.cli('init')[0],0)
        code, first = self.cli('submit','--command',str(self.command_file))
        self.assertEqual(code,0)
        self.assertEqual(first['status'],'completed')
        self.assertTrue(first['analyst_ack'])
        self.assertEqual(len({first['host_pid'],first['analyst_pid'],first['result']['worker_pid']}),3)
        code, later = self.cli('status','--message-id','request-1')
        self.assertEqual(code,0)
        self.assertEqual(later['result'],first['result'])
        code, replay = self.cli('submit','--command',str(self.command_file))
        self.assertEqual(code,0)
        self.assertEqual(replay['result'],first['result'])
        with closing(sqlite3.connect(self.db)) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT count(*) FROM command_binding').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts WHERE consumed_by IS NOT NULL').fetchone()[0],0)

    def test_conflicting_id_and_invalid_authority_do_not_execute(self):
        initialize(self.db)
        store = Store(self.db)
        first = runtime.submit(store,self.body)
        with self.assertRaisesRegex(ContractError,'^command_id_conflict$'):
            runtime.submit(store,self.body | {'correlation_id':'changed'})
        for changed in ({'sender_id':'other'},{'recipient_id':'other'},
                        {'task':self.body['task'] | {'activity':'send_campaign'}}):
            with self.subTest(changed=changed), self.assertRaises(ContractError):
                runtime.submit(store,self.body | changed)
        self.assertEqual(runtime.status(Store(self.db),'request-1')['result'],first['result'])

    def test_effect_before_terminal_failure_requires_reconciliation(self):
        initialize(self.db)
        output = io.StringIO()
        with patch.object(runtime,'apply_terminal',side_effect=ContractError('synthetic_failure')) as terminal:
            with patch.object(sys,'argv',['runtime','submit','--db',str(self.db),
                                         '--command',str(self.command_file)]), redirect_stdout(output):
                self.assertEqual(runtime.main(),3)
            terminal.assert_called_once()  # reached only after real worker returned
        self.assertEqual(json.loads(output.getvalue())['status'],'reconciliation_required')
        with patch.object(runtime,'worker',side_effect=AssertionError('must_not_run')):
            out = runtime.submit(Store(self.db),self.body)
        self.assertEqual(out['status'],'reconciliation_required')
        self.assertEqual(runtime.status(Store(self.db),'request-1')['status'],'reconciliation_required')

    def test_readback_rejects_inconsistent_result_and_terminal_binding(self):
        initialize(self.db)
        original = runtime.submit(Store(self.db),self.body)['result']
        for change in ({'message_id':'other'}, {'correlation_id':'other'},
                       {'fixture_digest':'0'*64}):
            with self.subTest(change=change):
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute('UPDATE command_binding SET result=?',
                               (runtime.canonical(original | change),))
                with self.assertRaisesRegex(ContractError,'^local_result_mismatch$'):
                    runtime.status(Store(self.db),'request-1')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE command_binding SET result=?',(runtime.canonical(original),))
            db.execute("UPDATE link_event_receipts SET task_id='other' WHERE terminal_result IS NOT NULL")
        with self.assertRaisesRegex(ContractError,'^terminal_read_unavailable$'):
            runtime.status(Store(self.db),'request-1')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE command_binding SET task_id=?',('other',))
        with self.assertRaisesRegex(ContractError,'^local_command_binding_mismatch$'):
            runtime.status(Store(self.db),'request-1')

    def test_incompatible_schema_and_reinit_preserve_existing_file(self):
        initialize(self.db)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('ALTER TABLE command_binding ADD COLUMN incompatible TEXT')
        before = self.db.read_bytes()
        with self.assertRaisesRegex(ContractError,'^incompatible_local_schema$'):
            Store(self.db)
        with self.assertRaises(FileExistsError):
            initialize(self.db)
        self.assertEqual(self.db.read_bytes(),before)


if __name__ == '__main__':
    unittest.main()
