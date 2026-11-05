"""Tests use disposable sentinel data only, never the owner's Windows files."""
import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from link_local.smoke_support import isolated_environment

ROOT = Path(__file__).resolve().parents[1]

class EnvironmentIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root/'data'; self.data.mkdir()
        self.source = self.root/'source'; self.source.mkdir()
    def tearDown(self): self.temp.cleanup()

    def test_all_link_overrides_replaced_and_secrets_removed(self):
        original = {'LINK_DB':'external.db','LINK_KEYS_FILE':'external.json','LINK_AGENT_TOKEN':'secret',
                    'LINK_UNKNOWN_FUTURE_OPTION':'unsafe','TEST_TOKENS':'secret','PATH':'safe-path'}
        result = isolated_environment(self.data,self.source,1234,inherited=original)
        self.assertEqual(result['LINK_DB'],str(self.data/'messages.sqlite3'))
        self.assertEqual(result['LINK_KEYS_FILE'],str(self.data/'agent_keys.json'))
        self.assertEqual(result['LINK_PORT'],'1234')
        self.assertNotIn('LINK_AGENT_TOKEN',result)
        self.assertNotIn('LINK_UNKNOWN_FUTURE_OPTION',result)
        self.assertNotIn('TEST_TOKENS',result)
        self.assertEqual(original['LINK_DB'],'external.db')

    def test_case_insensitive_windows_variables_removed(self):
        result = isolated_environment(self.data,self.source,1234,
                    inherited={'Link_Db':'external.db','link_keys_FILE':'keys.json','pythonHOME':'wrong'})
        self.assertNotIn('Link_Db',result)
        self.assertNotIn('link_keys_FILE',result)
        self.assertNotIn('pythonHOME',result)

    def test_python_injection_removed_and_os_environment_preserved(self):
        result = isolated_environment(self.data,self.source,1234,
                    inherited={'PYTHONPATH':'other','PYTHONHOME':'wrong','PYTHONINSPECT':'1',
                               'PYTHONSTARTUP':'evil.py','SystemRoot':r'C:\Windows','PATH':'trusted',
                               'COMSPEC':r'C:\Windows\System32\cmd.exe','TEMP':'tmp'})
        self.assertEqual(result['PYTHONPATH'],str(self.source))
        self.assertEqual(result['PYTHONNOUSERSITE'],'1')
        for name in ('PYTHONHOME','PYTHONINSPECT','PYTHONSTARTUP'): self.assertNotIn(name,result)
        self.assertEqual(result['SystemRoot'],r'C:\Windows')
        self.assertEqual(result['PATH'],'trusted')
        self.assertEqual(result['TEMP'],'tmp')

    def test_invalid_port_rejected(self):
        for port in (0,65536,True,'8765',None):
            with self.subTest(port=port), self.assertRaises(ValueError):
                isolated_environment(self.data,self.source,port)

    def test_nonexistent_or_shared_directory_rejected(self):
        for data,source in ((self.data,self.data),(self.root/'missing',self.source),(self.data,self.root/'missing')):
            with self.subTest(data=data,source=source), self.assertRaises(ValueError):
                isolated_environment(data,source,1234)


class SmokeSubprocessIsolationTests(unittest.TestCase):
    def run_isolated_smoke(self, filename):
        with tempfile.TemporaryDirectory(prefix='link-external-sentinel-') as temp:
            outside = Path(temp)
            db_path = outside/'operator.sqlite3'
            with closing(sqlite3.connect(db_path)) as db:
                db.execute('CREATE TABLE sentinel(value TEXT)')
                db.execute('INSERT INTO sentinel VALUES (?)',('keep untouched',))
                db.commit()
            keys = outside/'agent_keys.json'
            keys.write_text('{"sentinel":"this is not a LINK agent key file"}',encoding='utf-8')
            before = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in outside.iterdir()}
            parent = dict(os.environ, LINK_DB=str(db_path), LINK_KEYS_FILE=str(keys),
                          LINK_DATA_DIR=str(outside), LINK_AGENT_TOKEN='never use inherited token',
                          LINK_PORT='not-a-valid-port')
            # The parent script imports only the helper before normalizing its children.
            completed = subprocess.run([sys.executable,'-W','always::ResourceWarning',str(ROOT/filename)],
                                       cwd=ROOT,env=parent,capture_output=True,text=True,timeout=30)
            self.assertEqual(completed.returncode,0,completed.stderr[-1500:])
            self.assertIn('PASS:',completed.stdout)
            self.assertNotIn('ResourceWarning',completed.stderr)
            after = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in outside.iterdir()}
            self.assertEqual(before,after,'Smoke touched data outside its own temporary directory')
            self.assertNotIn('never use inherited token',completed.stdout+completed.stderr)

    def test_process_restart_smoke_does_not_touch_parent_installation(self):
        self.run_isolated_smoke('local_smoke.py')

    def test_coordinator_handoff_smoke_does_not_touch_parent_installation(self):
        self.run_isolated_smoke('handoff_smoke.py')

if __name__ == '__main__': unittest.main()
