"""Explicit readonly transports. No environment discovery, retries or mutations.

Render contract: https://api-docs.render.com/reference/retrieve-service
WEB protocol is a LOCAL proposal, not an endpoint deployed on runtime62.
Credentials must be supplied from existing custody; this module never issues one.
"""
import hashlib,json,os,re,ssl,stat
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import Request,build_opener,HTTPSHandler,HTTPRedirectHandler,ProxyHandler
from urllib.parse import urlsplit

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise PermissionError('Redirect forbidden')

def unique_object(pairs):
    value={}
    for k,v in pairs:
        if k in value:raise ValueError('Duplicate JSON field')
        value[k]=v
    return value

class HttpsJsonGet:
    def __init__(self):
        self._opener=build_opener(ProxyHandler({}),HTTPSHandler(context=ssl.create_default_context()),NoRedirect())
    def __call__(self,url,headers):
        p=urlsplit(url)
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.fragment:raise PermissionError('Exact HTTPS target required')
        request=Request(url,headers={**headers,'Accept':'application/json','Accept-Encoding':'identity'},method='GET')
        with self._opener.open(request,timeout=2) as response:
            if response.status!=200 or response.geturl()!=url:raise PermissionError('Unexpected HTTP result')
            if response.headers.get_content_type()!='application/json':raise PermissionError('JSON response required')
            raw=response.read(32769)
            if len(raw)>32768:raise PermissionError('Response too large')
        result=json.loads(raw,object_pairs_hook=unique_object)
        if type(result) is not dict:raise PermissionError('JSON object required')
        return result

class PrivateArchive:
    """Content-addressed records owned by the configured existing admin UID.

    Hash proves unchanged bytes, NOT their historical truth: the producer and
    explicit approval must bind the genuine API/DB evidence. No user JSON input.
    """
    def __init__(self,directory,*,owner_uid):
        self.path=Path(directory);self.uid=owner_uid
        if not self.path.is_absolute() or type(owner_uid) is not int:raise PermissionError('Explicit archive custody required')
    def read(self,reference):
        if type(reference) is not str or not re.fullmatch('[0-9a-f]{64}',reference):raise PermissionError('Archive hash required')
        directory=os.open(self.path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            ds=os.fstat(directory)
            if ds.st_uid!=self.uid or stat.S_IMODE(ds.st_mode)!=0o700:raise PermissionError('Private archive directory required')
            fd=os.open(reference+'.json',os.O_RDONLY|os.O_NOFOLLOW,dir_fd=directory)
            try:
                before=os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or before.st_uid!=self.uid or stat.S_IMODE(before.st_mode)!=0o600 or before.st_nlink!=1 or before.st_size>1048576:raise PermissionError('Private immutable record required')
                raw=b''
                while len(raw)<=1048576:
                    chunk=os.read(fd,min(65536,1048577-len(raw)))
                    if not chunk:break
                    raw+=chunk
                after=os.fstat(fd)
                if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):raise PermissionError('Archive changed during read')
            finally:os.close(fd)
        finally:os.close(directory)
        if hashlib.sha256(raw).hexdigest()!=reference:raise PermissionError('Archive content mismatch')
        value=json.loads(raw,object_pairs_hook=unique_object)
        if type(value) is not dict or 'sha256' in value:raise PermissionError('Archive envelope invalid')
        return dict(value,sha256=reference)
    def write_successor_preimage(self,record):
        """Owner-only derived metadata, never fabricate historical READ proof.

        Called only inside a separately authorized child-authority materializer.
        O_EXCL, fsync and full readback precede returning its content reference.
        """
        if type(record) is not dict or record.get('kind')!='CLOSED_SUCCESSOR_PREIMAGE' or 'sha256' in record:raise PermissionError('Only derived successor preimage archive may be written')
        raw=json.dumps(record,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        if len(raw)>1048576:raise PermissionError('Archive too large')
        reference=hashlib.sha256(raw).hexdigest()
        directory=os.open(self.path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            ds=os.fstat(directory)
            if ds.st_uid!=self.uid or stat.S_IMODE(ds.st_mode)!=0o700:raise PermissionError('Private archive directory required')
            try:fd=os.open(reference+'.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
            except FileExistsError:
                if self.read(reference)!=dict(record,sha256=reference):raise PermissionError('Existing archive differs')
                return reference
            try:
                offset=0
                while offset<len(raw):offset+=os.write(fd,raw[offset:])
                os.fsync(fd)
            finally:os.close(fd)
            os.fsync(directory)
        finally:os.close(directory)
        if self.read(reference)!=dict(record,sha256=reference):raise PermissionError('Archive readback differs')
        return reference

class AuthenticatedBridge:
    def __init__(self,*,render_token,render_owner,worker_service,web_service,web_origin,operator_cookie,archive,http_get=None,clock=None):
        if any(type(v) is not str or not v or '\n' in v or '\r' in v for v in (render_token,render_owner,worker_service,web_service,web_origin,operator_cookie)):raise PermissionError('Existing explicit custody required')
        if any(not re.fullmatch('srv-[a-z0-9]+',v) for v in (worker_service,web_service)) or worker_service==web_service:raise PermissionError('Exact service IDs required')
        p=urlsplit(web_origin)
        if p.scheme!='https' or not p.hostname or p.username or p.password or p.path or p.query or p.fragment:raise PermissionError('Exact WEB origin required')
        if type(archive) is not PrivateArchive:raise PermissionError('Concrete archive required')
        self._token=render_token;self._cookie=operator_cookie;self.owner=render_owner
        self.worker,self.web,self.origin=worker_service,web_service,web_origin
        self.archive=archive;self.get=http_get or HttpsJsonGet();self.clock=clock or (lambda:datetime.now(timezone.utc))
    def __repr__(self):return 'AuthenticatedBridge(<protected>)'
    def fetch_service(self,service):
        if service not in (self.worker,self.web):raise PermissionError('Foreign service')
        data=self.get('https://api.render.com/v1/services/'+service,{'Authorization':'Bearer '+self._token})
        if data.get('id')!=service or data.get('ownerId')!=self.owner or data.get('type')!=('background_worker' if service==self.worker else 'web_service') or data.get('suspended') not in ('suspended','not_suspended'):raise PermissionError('Provider identity mismatch')
        return dict(service={'id':service,'suspended':data['suspended']},fetched_at=self.clock(),account_id=self.owner,source='authenticated_render_connector')
    def fetch_runtime_state(self,service):
        if service!=self.web:raise PermissionError('Foreign WEB service')
        data=self.get(self.origin+'/operator/pilot/admin-observation',{'Cookie':self._cookie})
        if data.get('protocol_version')!=1 or data.get('service_id')!=service:raise PermissionError('WEB observation protocol mismatch')
        data['observed_at']=datetime.fromisoformat(data['observed_at'])
        data['source']='authenticated_existing_backend'
        return data
    def read_verified_archive(self,reference):return self.archive.read(reference)
    def start_supervisor(self,*,csrf_token,execute=False):
        """Existing authenticated START, no invented session or bypass.

        Only a durably consumed activation/pipeline action may call this. Lost
        HTTP ACK is uncertain and MUST NOT cause another POST, even if status
        later says stopped. Current runtime enforces context/session/T0 itself.
        """
        if execute is not True:raise PermissionError('START explicitly disabled')
        if type(csrf_token) is not str or not 1<=len(csrf_token)<=512 or any(ord(c)<32 or ord(c)>126 for c in csrf_token):raise PermissionError('Existing CSRF token required')
        url=self.origin+'/operator/pilot/supervisor/start'
        transport=HttpsJsonGet()
        request=Request(url,data=b'',method='POST',headers={'Cookie':self._cookie,
            'Origin':self.origin,'X-CSRF-Token':csrf_token,'Accept':'application/json','Accept-Encoding':'identity'})
        with transport._opener.open(request,timeout=2) as response:
            if response.status!=200 or response.geturl()!=url or response.headers.get_content_type()!='application/json':raise PermissionError('START not acknowledged')
            raw=response.read(1025)
            if len(raw)>1024:raise PermissionError('Unexpected START response')
        result=json.loads(raw,object_pairs_hook=unique_object)
        if result!={'supervisor_active':True}:raise PermissionError('START not acknowledged')
        return result
