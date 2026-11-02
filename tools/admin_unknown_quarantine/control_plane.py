"""LOCAL ONLY bounded Render adapter. No calls at import, no retry or grants.

Contract checked 2026-11-02 against official OpenAPI:
https://api-docs.render.com/openapi/render-public-api-1.json
PATCH serviceDetails.envSpecificDetails.startCommand; PUT env-vars/{key} value;
POST deploys commitId+clearCache; POST resume/suspend accepts202.
Mutations require the exact durable pipeline ledger ActionPermit.
An exception after send is UNCERTAIN, never permission to replay.
"""
import hashlib,json,re,ssl,signal,threading
from dataclasses import dataclass
from urllib.request import Request,build_opener,HTTPSHandler,ProxyHandler
from authenticated_bridge import NoRedirect,unique_object

BASE='https://api.render.com/v1'
COMMAND='python -B tools/admin_unknown_quarantine/worker_launch.py --run-approved'
FLAGS=frozenset(('NEXUS_OPERATOR_SUPERVISOR_ENABLED','NEXUS_OPERATOR_PILOT_REFRESH_ENABLED','NEXUS_OPERATOR_PILOT_CANCEL_ENABLED','NEXUS_OPERATOR_PILOT_RESCHEDULE_ENABLED'))
RUN='NEXUS_OPERATOR_PILOT_RUN_ID'
MANIFEST='NEXUS_PRIVATE_CUSTODIAN_MANIFEST_JSON'

def require(ok):
    if not ok:raise PermissionError('Control-plane contract rejected')
def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)
def hexstr(value,n):return type(value) is str and re.fullmatch('[0-9a-f]{%d}'%n,value) is not None

@dataclass(frozen=True,repr=False)
class RequestPlan:
    method:str
    path:str
    body_json:str
    expected:tuple
    @property
    def digest(self):return hashlib.sha256(canonical([self.method,self.path,self.body_json,list(self.expected)]).encode()).hexdigest()
    def __repr__(self):return 'RequestPlan(<metadata protected>)'

class BoundedRenderTransport:
    def __init__(self):self.opener=build_opener(ProxyHandler({}),HTTPSHandler(context=ssl.create_default_context()),NoRedirect())
    def __call__(self,method,path,body_json,token,expected):
        require(threading.current_thread() is threading.main_thread() and signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0))
        previous=signal.getsignal(signal.SIGALRM)
        def expired(*_):raise TimeoutError('Bounded control-plane request')
        signal.signal(signal.SIGALRM,expired);signal.setitimer(signal.ITIMER_REAL,3)
        try:return self._send(method,path,body_json,token,expected)
        finally:signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,previous)
    def _send(self,method,path,body_json,token,expected):
        require(method in ('GET','PUT','PATCH','POST') and re.fullmatch(r'/services/srv-[a-z0-9]+(?:/(?:env-vars/[A-Z_]+|deploys(?:/dep-[a-z0-9]+)?|resume|suspend))?',path) is not None)
        url=BASE+path
        headers={'Authorization':'Bearer '+token,'Accept':'application/json','Accept-Encoding':'identity'}
        body=body_json.encode() if body_json else None
        if body is not None:headers['Content-Type']='application/json'
        request=Request(url,data=body,headers=headers,method=method)
        # Explicit socket timeout + finite response size. Caller retains the
        # outer whole-operation deadline; no redirects/proxies/retry permitted.
        with self.opener.open(request,timeout=2) as response:
            require(response.status in expected and response.geturl()==url)
            raw=response.read(65537);require(len(raw)<=65536)
            if not raw:return {}
            require(response.headers.get_content_type()=='application/json')
        result=json.loads(raw,object_pairs_hook=unique_object);require(type(result) is dict)
        return result

class RenderControlPlane:
    def __init__(self,*,token,owner,web,worker,candidate_commit,approved_python_executable=None,transport=None):
        require(all(type(v) is str and v and all(33<=ord(c)<=126 for c in v) for v in (token,owner,web,worker)))
        require(all(re.fullmatch('srv-[a-z0-9]+',v) for v in (web,worker)) and web!=worker and hexstr(candidate_commit,40))
        self._token=token;self.owner=owner;self.web=web;self.worker=worker;self.commit=candidate_commit
        self.python=approved_python_executable
        if self.python is not None:require(type(self.python) is str and self.python.startswith('/') and all(33<=ord(c)<=126 for c in self.python))
        self._transport=transport or BoundedRenderTransport()
    def __repr__(self):return 'RenderControlPlane(<protected>)'
    def _service(self,service):require(service in (self.web,self.worker))
    def inspect_service(self,service):
        self._service(service)
        data=self._transport('GET','/services/'+service,'',self._token,(200,))
        require(type(data) is dict and data.get('id')==service and data.get('ownerId')==self.owner and data.get('type')==('web_service' if service==self.web else 'background_worker'))
        return data
    def poll_deploy(self,service,deploy_id):
        self._service(service);require(type(deploy_id) is str and re.fullmatch('dep-[a-z0-9]+',deploy_id))
        self.inspect_service(service)
        data=self._transport('GET','/services/'+service+'/deploys/'+deploy_id,'',self._token,(200,))
        require(type(data) is dict and data.get('id')==deploy_id and data.get('commit',{}).get('id')==self.commit)
        require(data.get('status') in ('created','queued','build_in_progress','update_in_progress','live','deactivated','build_failed','update_failed','canceled','pre_deploy_in_progress','pre_deploy_failed'))
        return data
    def plan(self,action):
        require(type(action) is dict and type(action.get('service')) is str)
        service=action['service'];self._service(service);kind=action.get('action');path='/services/'+service
        if kind=='set_env_single':
            require(set(action)=={'action','service','key','value'})
            key,value=action['key'],action['value'];require(type(key) is str and type(value) is str and len(value)<=8192)
            if service==self.web:
                require(key in FLAGS or key==RUN)
                if key in FLAGS:require(value in ('0','1'))
                else:require(re.fullmatch('[A-Za-z0-9_-]{1,128}',value) is not None)
            else:
                require(key==MANIFEST)
                metadata=json.loads(value,object_pairs_hook=unique_object)
                require(type(metadata) is dict and set(metadata)=={'run_id','custodian_nonce','approved_by','code_hash','deployment_ref','python_executable'})
                require(all(type(v) is str and 0<len(v)<=512 and all(32<=ord(c)<=126 for c in v) for v in metadata.values()))
                require(hexstr(metadata['custodian_nonce'],64) and metadata['code_hash']=='f712fd84d5c47c5c2f1410e14aa8078bd9b2d31cf5cf702591d1ea2d095057c1')
                require(self.python is not None and metadata['python_executable']==self.python)
                value=canonical(metadata)
            return RequestPlan('PUT',path+'/env-vars/'+key,canonical({'value':value}),(200,))
        if kind=='patch_worker_start':
            require(set(action)=={'action','service','startCommand'} and service==self.worker and action['startCommand']==COMMAND)
            return RequestPlan('PATCH',path,canonical({'serviceDetails':{'envSpecificDetails':{'startCommand':COMMAND}}}),(200,))
        if kind=='deploy':
            require(set(action)=={'action','service','commitId'} and action['commitId']==self.commit)
            return RequestPlan('POST',path+'/deploys',canonical({'commitId':self.commit,'clearCache':'do_not_clear'}),(201,202))
        require(kind in ('resume','suspend') and set(action)=={'action','service'})
        return RequestPlan('POST',path+'/'+kind,'',(202,))
    def apply(self,action,*,capability=None,execute=False):
        require(execute is True)
        plan=self.plan(action)
        self.inspect_service(action['service'])
        from pipeline_ledger import ActionPermit
        require(type(capability) is ActionPermit)
        return capability.execute(plan.digest,lambda:self._transport(plan.method,plan.path,plan.body_json,self._token,plan.expected))
