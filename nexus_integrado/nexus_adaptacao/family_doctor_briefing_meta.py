"""Explicit doctor custody and bounded Meta TEST template transport; default-off.

No environment discovery, writes to custody, credentials, recipients or approvals.
No patient outbound permission is consulted. Production host must inject approved
DB/cipher/token custody; this module does not instantiate or enable any of them.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime,timezone
import hashlib,hmac,json,re,time,urllib.request
from .briefing_process import bounded_call,ProcessUnavailable
from .google_oauth_pg_storage import EnvelopeCipher
from .family_doctor_briefing_delivery import DoctorRecipient,PURPOSE
from .family_pilot_send_once import _NoRedirect,_TEST_PHONE,_VERSION
from .family_pilot_receipts import _PROVIDER
from .integration_envelope import _reject_duplicate_json_fields

BODY='Motivo: {{1}}\nConsulta: {{2}}\nExames: {{3}}'

@dataclass(frozen=True)
class DoctorTemplate:
    name: str
    language: str
    body: str
    phone_id: str
    approval_ref: str
    valid_until: datetime


def locator(clinic,professional,digest):
    return hashlib.sha256(json.dumps([PURPOSE,clinic,professional,digest],separators=(',',':')).encode()).digest()


class DoctorBriefingCustodyPG:
    def __init__(self,*,connect,cipher,digest_key,clock,enabled=False):
        if (not callable(connect) or type(cipher) is not EnvelopeCipher or type(digest_key) is not bytes
                or len(digest_key)<32 or not callable(clock)):raise ValueError('Protected doctor custody required')
        self.connect=connect;self._cipher=cipher;self._key=digest_key;self.clock=clock;self.enabled=enabled is True
    def __repr__(self):return 'DoctorBriefingCustodyPG(<protected>)'
    def _read(self,clinic,professional,digest,purpose):
        if not self.enabled or purpose!=PURPOSE:raise PermissionError('Doctor custody unavailable')
        try:
            with self.connect() as conn,closing(conn.cursor()) as cur:
                cur.execute('''SELECT p.authorized,p.consent_confirmed,p.valid_until,p.approval_ref,
                    c.role,c.consent_confirmed,p.recipient_key_id,p.recipient_nonce,p.recipient_ciphertext,
                    p.template_approved,p.template_name,p.template_language,p.template_body,p.meta_phone_id,p.template_components
                    FROM nexus_family_doctor_briefing_policy_v1 p
                    JOIN nexus_family_pilot_contacts c ON c.clinic_id=p.clinic_id AND c.contact_digest=p.doctor_digest
                    WHERE p.clinic_id=%s AND p.professional_id=%s AND p.doctor_digest=%s AND p.purpose=%s''',
                    (clinic,professional,digest,purpose))
                row=cur.fetchone()
            now=self.clock()
            if (not row or row[0] is not True or row[1] is not True or row[2]<=now
                    or type(row[3]) is not str or not 1<=len(row[3])<=250 or row[4]!='MEDICO' or row[5] is not True
                    or row[9] is not True or type(row[10]) is not str or not re.fullmatch('[a-z][a-z0-9_]{0,127}',row[10])
                    or type(row[11]) is not str or not re.fullmatch('[a-z]{2}(?:_[A-Z]{2})?',row[11])
                    or row[12]!=BODY or row[13]!=_TEST_PHONE
                    or row[14]!=[{'type':'BODY','text':BODY}]):raise ValueError()
            raw=self._cipher.open(PURPOSE,locator(clinic,professional,digest),row[6:9])
            record=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields)
            if type(record) is not dict or set(record)!={'clinic','professional','doctor_digest','purpose','phone'}:raise ValueError()
            recipient=DoctorRecipient(**record)
            if ((recipient.clinic,recipient.professional,recipient.doctor_digest,recipient.purpose)!=(clinic,professional,digest,purpose)
                    or type(recipient.phone) is not str or not re.fullmatch('[0-9]{10,15}',recipient.phone)):raise ValueError()
            actual=hmac.new(self._key,('family_contact\0'+clinic+'\0'+recipient.phone).encode(),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(actual,digest):raise ValueError()
            return recipient,DoctorTemplate(row[10],row[11],row[12],row[13],row[3],row[2])
        except Exception:raise PermissionError('Doctor custody unavailable') from None
    def resolve(self,clinic,professional,digest,purpose):return self._read(clinic,professional,digest,purpose)[0]
    def template(self,recipient):
        current,config=self._read(recipient.clinic,recipient.professional,recipient.doctor_digest,recipient.purpose)
        if current!=recipient:raise PermissionError('Doctor custody changed')
        return config


def _http_attempt(endpoint,token,payload,timeout):
    """One request, no redirect/retry; called only inside disposable child process."""
    req=urllib.request.Request(endpoint,data=json.dumps(payload,separators=(',',':')).encode(),method='POST',
        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({}),_NoRedirect).open(req,timeout=timeout) as response:
        if response.status!=200:return None
        raw=response.read(4097)
    if len(raw)>4096:return None
    obj=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields)
    messages=obj.get('messages') if type(obj) is dict else None
    if (type(messages) is not list or len(messages)!=1 or type(messages[0]) is not dict
            or type(messages[0].get('id')) is not str or not _PROVIDER.fullmatch(messages[0]['id'])):return None
    return messages[0]['id']


def _custody_call(factory,operation,args):
    # Factory builds fresh DB/key clients INSIDE child; never inherit connections.
    custody=factory()
    if type(custody) is not DoctorBriefingCustodyPG:raise PermissionError()
    if operation=='resolve':return custody.resolve(*args)
    if operation=='template':return custody.template(*args)
    raise PermissionError()


class ProcessDoctorCustody:
    def __init__(self,*,factory,timeout_seconds=2,process_context=None,clock=time.monotonic,enabled=False):
        if not callable(factory) or not .25<timeout_seconds<=5:raise ValueError('Spawn-safe custody factory required')
        self.factory=factory;self.timeout=timeout_seconds;self.context=process_context;self.clock=clock;self.enabled=enabled is True
    def __repr__(self):return 'ProcessDoctorCustody(<protected>)'
    def _call(self,operation,args,timeout=None):
        if not self.enabled:raise PermissionError('Doctor custody disabled')
        try:return bounded_call(_custody_call,(self.factory,operation,args),
            timeout_seconds=min(self.timeout,timeout) if timeout is not None else self.timeout,
            context=self.context,clock=self.clock)
        except Exception:raise PermissionError('Doctor custody unavailable') from None
    def resolve(self,*args):return self._call('resolve',args)
    def template(self,recipient,timeout_seconds=None):return self._call('template',(recipient,),timeout_seconds)


def _load_token(loader,phone,purpose):
    token=loader(phone,purpose)
    if type(token) is not str or not 32<=len(token)<=8192 or any(c.isspace() for c in token):
        raise PermissionError('Protected Meta token unavailable')
    return token


def _http_call(endpoint,token,payload,deadline,clock):
    remaining=deadline-clock()
    if remaining<=0:return None
    return _http_attempt(endpoint,token,payload,remaining)


class DoctorMetaTemplateTransport:
    def __init__(self,*,custody,load_token,graph_version,clock=lambda:datetime.now(timezone.utc),
                 monotonic=time.monotonic,process_context=None,enabled=False):
        if (type(custody) is not ProcessDoctorCustody or not callable(load_token) or not callable(clock)
                or not callable(monotonic) or type(graph_version) is not str or not _VERSION.fullmatch(graph_version)):
            raise ValueError('Explicit Meta doctor transport configuration required')
        self.custody=custody;self._token=load_token;self.version=graph_version;self.clock=clock
        self._mono=monotonic;self._context=process_context;self.enabled=enabled is True
    def __repr__(self):return 'DoctorMetaTemplateTransport(<protected>)'
    def __call__(self,recipient,text,*,timeout_seconds):
        if not self.enabled:raise PermissionError('Doctor transport disabled')
        if type(recipient) is not DoctorRecipient or recipient.purpose!=PURPOSE:raise PermissionError('Doctor scope required')
        if type(timeout_seconds) not in (int,float) or not 0<timeout_seconds<=5:raise ValueError('Bounded attempt required')
        # Budget includes custody/token retrieval: no HTTP if they consumed it.
        deadline=self._mono()+timeout_seconds
        config=self.custody.template(recipient,timeout_seconds=deadline-self._mono())
        if (config.valid_until-self.clock()).total_seconds()<=timeout_seconds:raise PermissionError('Template authorization expires')
        lines=text.splitlines() if type(text) is str else []
        prefixes=('Motivo: ','Consulta: ','Exames: ')
        if len(lines)!=3 or any(not line.startswith(prefix) or not line[len(prefix):] for line,prefix in zip(lines,prefixes)):
            raise ValueError('Exactly three briefing fields required')
        if len(text)>2048:raise ValueError('Briefing too long')
        try:token=bounded_call(_load_token,(self._token,config.phone_id,PURPOSE),
            timeout_seconds=deadline-self._mono(),context=self._context,clock=self._mono)
        except Exception:raise PermissionError('Protected Meta token unavailable') from None
        if type(token) is not str or not 32<=len(token)<=8192 or any(c.isspace() for c in token):raise PermissionError('Protected Meta token unavailable')
        payload={'messaging_product':'whatsapp','recipient_type':'individual','to':recipient.phone,'type':'template',
            'template':{'name':config.name,'language':{'code':config.language},'components':[{'type':'body',
                'parameters':[{'type':'text','text':line[len(prefix):]} for line,prefix in zip(lines,prefixes)]}]}}
        # All blocking dependencies are supervised; HTTP gets only the remaining
        # budget. A child starting late checks the deadline BEFORE constructing POST.
        remaining=deadline-self._mono()
        if remaining<=.25:raise PermissionError('Delivery deadline exceeded before HTTP')
        try:
            result=bounded_call(_http_call,('https://graph.facebook.com/'+self.version+'/'+config.phone_id+'/messages',
                token,payload,deadline-.25,self._mono),timeout_seconds=remaining,context=self._context,clock=self._mono)
            return result if type(result) is str and _PROVIDER.fullmatch(result) else None
        except ProcessUnavailable:return None
