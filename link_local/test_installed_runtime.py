"""Installed-profile tests use Linux fixtures, never the owner's Windows PC."""
import asyncio
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from websockets.asyncio.client import connect
from link_local import installed_runtime as runtime
from link_local import windows_evidence
from link_local.test_windows_evidence import fixture, NOW

ROOT = Path(__file__).resolve().parents[1]


class InstalledRuntimeTests(unittest.TestCase):
    def test_fixed_profile_removes_overrides_and_inherited_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = {'LINK_DB':'other.db','Link_Keys_File':'other.json','LINK_PORT':'9',
                   'LINK_AGENT_TOKEN':'private', 'PYTHONPATH':'other-code',
                   'pythonHOME':'other-python', 'PATH':'system-path', 'SystemRoot':'Windows'}
            runtime.configure(root, env)
            self.assertEqual(env, {'LINK_DATA_DIR':str(root),
                'LINK_DB':str(root/'messages.sqlite3'),
                'LINK_KEYS_FILE':str(root/'agent_keys.json'), 'LINK_PORT':'8765',
                'PATH':'system-path', 'SystemRoot':'Windows'})
            self.assertEqual(list(root.iterdir()), [])

    def test_bad_root_does_not_change_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            env={'LINK_AGENT_TOKEN':'keep'}; before=dict(env)
            with self.assertRaises(FileNotFoundError):
                runtime.configure(Path(temp)/'missing',env)
            self.assertEqual(env,before)

    def test_profile_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            env={'LINK_DB':'old'}
            runtime.configure(Path(temp),env); before=dict(env)
            runtime.configure(Path(temp),env)
            self.assertEqual(env,before)

    def test_main_fails_closed_without_verified_installation(self):
        with (patch.object(runtime,'installation_root',side_effect=RuntimeError('private path')),
             contextlib.redirect_stderr(io.StringIO()) as err,
             patch.object(runtime.runpy,'run_module') as launch):
            self.assertEqual(runtime.main(['server']),2)
        launch.assert_not_called()
        self.assertNotIn('private path',err.getvalue())

    @unittest.skipIf(sys.platform == 'win32', 'Linux-only platform guard evidence')
    def test_non_windows_process_refuses_without_starting_service(self):
        p=subprocess.run([sys.executable,'-E','-s','-m','link_local.installed_runtime','server'],
            cwd=ROOT,capture_output=True,text=True,timeout=5)
        self.assertEqual(p.returncode,2)
        self.assertIn('installation/interpreter not verified',p.stderr)
        self.assertEqual(p.stdout,'')

    def test_only_fixed_component_can_be_dispatched(self):
        with contextlib.redirect_stderr(io.StringIO()), patch.object(runtime.runpy,'run_module') as launch:
            with self.assertRaises(SystemExit) as exc:
                runtime.main(['arbitrary.shell'])
        self.assertEqual(exc.exception.code,2)
        launch.assert_not_called()

    def test_dispatch_applies_profile_before_module_import(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            def dispatched(module,run_name):
                self.assertEqual(module,'link_local.heartbeat')
                self.assertEqual(os.environ['LINK_DB'],str(root/'messages.sqlite3'))
                self.assertNotIn('LINK_AGENT_TOKEN',os.environ)
            with patch.object(runtime,'installation_root',return_value=root), \
                 patch.dict(os.environ,{'LINK_DB':'other','LINK_AGENT_TOKEN':'private'}), \
                 patch.object(runtime.runpy,'run_module',side_effect=dispatched), \
                 patch.object(sys,'argv',['test']):
                self.assertEqual(runtime.main(['health']),0)

    def test_legacy_task_is_not_considered_pinned_operational_evidence(self):
        for role,module in [('server','server'),('health','heartbeat')]:
            f=fixture(); f['tasks'][role]['action']['arguments']='-m link_local.'+module
            result=windows_evidence.evaluate(f,now=NOW)
            self.assertEqual(result['gates'][role+'_task_identity']['status'],'fail')
            self.assertFalse(result['transport_operational_evidence'])


class InstalledProfileProcessTests(unittest.IsolatedAsyncioTestCase):
    async def test_configured_server_ignores_external_database_and_keys(self):
        # Runs the SAME configure helper before the actual broker import.
        # Main's Windows identity/path guards are tested separately, not bypassed on a PC.
        with tempfile.TemporaryDirectory(prefix='link-profile-') as temp:
            top=Path(temp); own=top/'installed'; own.mkdir(); other=top/'external'; other.mkdir()
            db=other/'other.sqlite3'
            with contextlib.closing(sqlite3.connect(db)) as conn:
                conn.execute('CREATE TABLE sentinel(data TEXT)'); conn.commit()
            keys=other/'other.json'; keys.write_text('do not read',encoding='utf-8')
            before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in other.iterdir()}
            token=secrets.token_urlsafe(48)
            (own/'agent_keys.json').write_text(json.dumps({'Analista':token}),encoding='utf-8')
            # Use an ephemeral loopback port solely to avoid collisions in this test.
            with socket.socket() as s:
                s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
            script=top/'profile_fixture.py'
            script.write_text("import sys,runpy\nfrom pathlib import Path\nsys.path.insert(0,sys.argv[1])\n"
                "from link_local.installed_runtime import configure\nconfigure(Path(sys.argv[2]))\n"
                "from link_local import server\nserver.PORT=int(sys.argv[3])\n"
                "import asyncio\nasyncio.run(server.main())\n",encoding='utf-8')
            env=dict(os.environ,LINK_DB=str(db),LINK_KEYS_FILE=str(keys),LINK_PORT='bad',
                     PYTHONPATH='wrong',LINK_AGENT_TOKEN='not-an-agent-token')
            proc=await asyncio.create_subprocess_exec(sys.executable,'-E','-s',str(script),str(ROOT),str(own),str(port),
                env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            try:
                line=await asyncio.wait_for(proc.stdout.readline(),5)
                self.assertIn(b'LINK listening',line)
                async with connect(f'ws://127.0.0.1:{port}') as ws:
                    await ws.send(json.dumps({'agent':'Analista','token':token}))
                    self.assertEqual(json.loads(await ws.recv())['type'],'ready')
                    await ws.send(json.dumps({'type':'ping'}))
                    self.assertEqual(json.loads(await ws.recv())['type'],'pong')
            finally:
                if proc.returncode is None: proc.terminate()
                await asyncio.wait_for(proc.communicate(),5)
            after={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in other.iterdir()}
            self.assertEqual(before,after)
            self.assertTrue((own/'messages.sqlite3').is_file())


if __name__=='__main__': unittest.main()
