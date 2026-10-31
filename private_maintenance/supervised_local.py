"""Local observations ONLY. Does not authenticate Render control-plane state.

Expected process/config identifiers are constraints supplied by the supervising
administrator from actual observations. They are not authorization receipts.
No shell command execution, arbitrary URLs, cookies or control-plane tokens.
"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import time

SHA='254b9dc0b6392da935e317bbfe8b58e2bf3c8105'
GATE='NEXUS_OPERATOR_SUPERVISOR_ENABLED'


def need(value):
    if not value:raise PermissionError('Current local maintenance evidence unavailable')


class LocalChecks:
    def __init__(self,*,master,worker,master_cmd_sha,worker_cmd_sha,instance,service,
                 source_root,port,proc=Path('/proc'),launcher_cmd_sha=None,
                 launcher_starttime=None,launcher_exe=None):
        need(type(master) is int and type(worker) is int and master>1 and worker>1 and master!=worker)
        need(all(type(x) is str and x for x in (instance,service)))
        need(all(len(x)==64 and set(x)<=set('0123456789abcdef') for x in (master_cmd_sha,worker_cmd_sha)))
        need(type(port) is int and 1<=port<=65535)
        self.master,self.worker=master,worker
        self.command_hashes={master:master_cmd_sha,worker:worker_cmd_sha}
        self.instance,self.service=instance,service
        self.source_root=Path(source_root).resolve();self.port=port;self.proc=proc
        launcher=(launcher_cmd_sha,launcher_starttime,launcher_exe)
        self.launcher=None
        if any(x is not None for x in launcher):
            need(type(launcher_cmd_sha) is str and len(launcher_cmd_sha)==64
                and set(launcher_cmd_sha)<=set('0123456789abcdef'))
            need(type(launcher_starttime) is int and launcher_starttime>0)
            need(type(launcher_exe) is str and launcher_exe.startswith('/')
                and launcher_exe.split('/')[-1]=='bash' and '..' not in launcher_exe.split('/'))
            self.launcher=launcher
        self.initial=None;self.deadline=time.monotonic()+900

    def _launcher(self,master_identity):
        if self.launcher is None:return None
        # Deliberately narrow: only Render's observed PID1 Bash, direct parent
        # of the pinned master. No generic wrapper/ancestor allowlist.
        need(master_identity[1]==1)
        path=self.proc/'1';cmd_sha,starttime,exe=self.launcher
        fields=(path/'stat').read_text().rsplit(')',1)[1].split()
        need(fields[0] not in ('Z','X') and int(fields[1])==0 and int(fields[19])==starttime)
        need((path/'comm').read_text().strip()=='bash')
        cmd=(path/'cmdline').read_bytes()
        need(hashlib.sha256(cmd).hexdigest()==cmd_sha)
        need(cmd.split(b'\0',1)[0] in (b'bash',exe.encode()))
        need(os.readlink(path/'exe')==exe)
        return (1,0,starttime,cmd_sha,exe)

    def _inventory(self,identities):
        launcher=self._launcher(identities[0])
        suspects=[]
        for path in self.proc.iterdir():
            if not path.name.isdecimal():continue
            try:
                cmd=(path/'cmdline').read_bytes()
                comm=(path/'comm').read_text().strip()
            except FileNotFoundError:continue
            pid=int(path.name)
            if pid==1 and launcher is not None:continue
            if (b'gunicorn' in cmd or b'nexus_adaptacao.operator_supervisor_wsgi' in cmd
                    or comm=='gunicorn'):
                suspects.append(pid)
        need(set(suspects)=={self.master,self.worker})
        return launcher

    def _process(self,pid):
        path=self.proc/str(pid)
        stat=(path/'stat').read_text().rsplit(')',1)[1].split()
        need(stat[0] not in ('Z','X'))
        # These are field 4 (PPID) and field 22 (starttime) after the comm field.
        parent,start=int(stat[1]),int(stat[19])
        cmd=(path/'cmdline').read_bytes()
        need(hashlib.sha256(cmd).hexdigest()==self.command_hashes[pid])
        need(b'gunicorn' in cmd and b'nexus_adaptacao.operator_supervisor_wsgi:application' in cmd)
        wanted={GATE,'RENDER_GIT_COMMIT','RENDER_INSTANCE_ID','RENDER_SERVICE_ID'}
        env={}
        for field in (path/'environ').read_bytes().split(b'\0'):
            key,sep,value=field.partition(b'=')
            if sep and key.decode('ascii',errors='ignore') in wanted:
                name=key.decode('ascii');need(name not in env);env[name]=value.decode('utf-8')
        need(env=={GATE:'0','RENDER_GIT_COMMIT':SHA,'RENDER_INSTANCE_ID':self.instance,
                   'RENDER_SERVICE_ID':self.service})
        cwd=(path/'cwd').resolve(strict=True)
        need(self.source_root==cwd or cwd in self.source_root.parents)
        return pid,parent,start,str(cwd)

    def _routes(self):
        for route,status in (('/healthz',200),('/operator/pilot/supervisor',503),('/webhook',503)):
            conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=2)
            try:
                conn.request('GET',route)
                response=conn.getresponse();need(response.status==status)
                raw=response.read(4097);need(len(raw)<=4096)
                data=json.loads(raw)
                if status==200:need(type(data) is dict and set(data)=={'alive','production_ready'}
                    and data['alive'] is True and data['production_ready'] is False)
                else:need(data=={'error':'supervisor_unavailable'})
            finally:conn.close()

    def check(self):
        need(type(SHA) is str and len(SHA)==40 and set(SHA)<=set('0123456789abcdef'))
        need(time.monotonic()<self.deadline)
        need(os.environ.get(GATE)=='0')
        identities=(self._process(self.master),self._process(self.worker))
        need(identities[1][1]==self.master)
        launcher=self._inventory(identities)
        manifest=json.loads(Path(__file__).with_name('deployment_sources.json').read_text())
        need(manifest['commit']==SHA and bool(manifest['files']))
        for relative,digest in manifest['files'].items():
            file=(self.source_root/relative).resolve(strict=True)
            need(self.source_root in file.parents and hashlib.sha256(file.read_bytes()).hexdigest()==digest)
        self._routes()
        # Detect a process replaced while collecting observations.
        need(identities==(self._process(self.master),self._process(self.worker)))
        need(launcher==self._launcher(identities[0]))
        identities=identities+(launcher,)
        if self.initial is None:self.initial=identities
        need(identities==self.initial)
        return None
