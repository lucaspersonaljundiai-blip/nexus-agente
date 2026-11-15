"""Fresh-process startup checks with fictitious settings and loopback HTTP only."""
import json,os,socket,subprocess,sys,time,unittest,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'nexus_integrado'))
from nexus_adaptacao.current_test_supervisor_wsgi import REQUIRED,SERVICE,HOST


class Startup(unittest.TestCase):
    def test_private_cli_help_imports_without_harness_paths_or_credentials(self):
        for script,flag in (('run_current_test_finite_custody_once.py','--owner-authorized-current-test-five-minute-custody-once'),('run_current_test_pair_refresh_once.py','--owner-authorized-current-test-pair-refresh-once')):
            result=subprocess.run([sys.executable,str(ROOT/'scripts'/script),'--help'],cwd=ROOT,env={'PATH':os.defpath},capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn(flag,result.stdout)
    def test_real_pinned_gunicorn_starts_one_inert_worker(self):
        import gunicorn
        self.assertEqual(gunicorn.__version__,'26.2.0')
        env=dict(REQUIRED,PATH=os.environ.get('PATH',os.defpath),
            RENDER_SERVICE_ID=SERVICE,NEXUS_GOOGLE_ENROLLMENT_HOST=HOST,
            NEXUS_GOOGLE_ENROLLMENT_PASSWORD='p'*43,NEXUS_SOLO_TEST_RECIPIENT='5511999999999',
            NEXUS_OPERATOR_PILOT_RUN_ID='fixture-startup-0001')
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        command=[sys.executable,'-m','gunicorn','--config','nexus_integrado/gunicorn_meta_lab_conf.py','--chdir','nexus_integrado',
            'nexus_adaptacao.current_test_supervisor_wsgi:application','--bind','127.0.0.1:'+str(port),'--workers','1','--threads','2','--timeout','30','--access-logfile','/dev/null']
        process=subprocess.Popen(command,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        body=None
        try:
            deadline=time.monotonic()+8
            while process.poll() is None and time.monotonic()<deadline:
                try:
                    with urllib.request.urlopen('http://127.0.0.1:'+str(port)+'/healthz',timeout=.2) as response:body=json.load(response)
                    break
                except OSError:time.sleep(.05)
        finally:
            if process.poll() is None:process.terminate()
            try:out,error=process.communicate(timeout=5)
            except subprocess.TimeoutExpired:process.kill();out,error=process.communicate();self.fail('Fixture worker did not stop')
        self.assertEqual(body,{'alive':True,'production_ready':False},error)
        self.assertEqual(process.returncode,0,error)


if __name__=='__main__':unittest.main()
