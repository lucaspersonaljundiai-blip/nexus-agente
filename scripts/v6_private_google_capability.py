"""Private V6 vault/policy capability; no browser/session impersonation.

The existing Calendar.events WRITE credential also permits Events GET. This
adapter explicitly uses that grant, never labels it READ-only and never opens
the legacy READ vault. The busy-query path performs GET only and rechecks the
current V6 policy/credential around the existing conservative event parser.
"""
from datetime import datetime,timezone,timedelta
from dataclasses import replace
import json
import urllib.error
import urllib.request
from urllib.parse import quote

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import TestCalendarGrant,HttpRequest,HttpResponse
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault,StoredWriteCredentialSnapshot
from nexus_integrado.nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_integrado.nexus_adaptacao.google_readonly import fetch_google_busy_snapshot
from nexus_integrado.nexus_adaptacao.operator_whatsapp_send import _NoRedirect
from .v6_private_pilot_config import unique


class V6CurrentWriteAuthority:
    def __init__(self,*,binding,config,vault,policies,clock,approved):
        if (type(vault) is not PostgresWriteCredentialVault or type(policies) is not PostgresWritePolicyRepository
                or vault._storage.name!='v6-isolated-v1' or policies._storage.name!='v6-isolated-v1'
                or vault._db._connect!=policies._db._connect
                or vault._cipher is not policies._cipher or vault._index!=policies._index
                or not callable(clock) or not callable(approved)):
            raise PermissionError('Private V6 custody required')
        self.binding,self.config=binding,config
        self.vault,self.policies,self.clock,self.approved=vault,policies,clock,approved
        self.initial=None;self.last_checked=None

    def snapshot(self):
        b,c=self.binding,self.config
        before=self.clock()
        if (not self.approved() or not c.opens_at<=before<c.closes_at or not c.eligible(b,now=before)
                or self.last_checked is not None and before<self.last_checked):raise PermissionError()
        fields={k:b[k] for k in ('operator_id','clinic_id','calendar_id','google_account')}
        scoped=fields|{k:b[k] for k in ('professional_id','unit_id')}
        cancel=self.policies._load_binding(scoped,c.closes_at,include_cancel=True)
        reschedule=self.policies._load_binding(scoped,c.closes_at,include_reschedule=True)
        if cancel.cancel_authorized is not False or reschedule.reschedule_authorized is not False:raise PermissionError()
        policy=replace(cancel,cancel_authorized=False)
        if policy!=replace(reschedule,reschedule_authorized=False):raise PermissionError()
        if (policy.write_enrollment_authorized is not True or policy.clinic_write_consented is not True
                or policy.create_authorized is not True or policy.paused is not False or policy.revoked is not False
                or policy.refresh_authorized is not False or policy.cancel_authorized is not False
                or policy.reschedule_authorized is not False or c.authority_until>policy.valid_until):
            raise PermissionError()
        credential=self.vault._load_access_binding(fields,c.closes_at)
        after=self.clock()
        if (type(credential) is not StoredWriteCredentialSnapshot
                or tuple(getattr(credential,k) for k in fields)!=tuple(fields.values())
                or credential.credential_ref!=policy.credential_ref or credential.granted_scopes!=WRITE_SCOPES
                or not before<=after<c.closes_at or c.authority_until+timedelta(minutes=2)>=credential.expires_at
                or not self.approved()):raise PermissionError()
        current=(policy,credential)
        if self.initial is not None and (current!=self.initial or credential.access_token!=self.initial[1].access_token):
            raise PermissionError()
        if self.initial is None:self.initial=current
        self.last_checked=after
        return current

    def current(self):
        try:self.snapshot();return True
        except Exception:return False

    def grant(self):
        _,credential=self.snapshot();b=self.binding
        return TestCalendarGrant(b['clinic_id'],b['calendar_id'],b['professional_id'],b['unit_id'],
            credential.expires_at,credential.access_token,credential.granted_scopes,True)


class V6GoogleCalendarTransport:
    def __init__(self,authority,*,opener=None):
        if type(authority) is not V6CurrentWriteAuthority:raise ValueError()
        self.authority,self.opener=authority,opener

    def __call__(self,request):
        try:
            if type(request) is not HttpRequest or request.method not in ('GET','POST'):raise ValueError()
            b=self.authority.binding
            base='https://www.googleapis.com/calendar/v3/calendars/'+quote(b['calendar_id'],safe='')+'/events'
            if request.method=='GET':
                suffix=request.url.removeprefix(base+'/')
                if not request.url.startswith(base+'/') or len(suffix)!=64 or any(x not in '0123456789abcdef' for x in suffix):raise ValueError()
            elif request.url!=base+'?sendUpdates=none':raise ValueError()
            _,credential=self.authority.snapshot()
            if request.headers.get('Authorization')!='Bearer '+credential.access_token:raise ValueError()
            raw=None if request.body is None else json.dumps(request.body,separators=(',',':')).encode()
            if raw is not None and len(raw)>8192:raise ValueError()
            req=urllib.request.Request(request.url,method=request.method,headers=request.headers,data=raw)
            open_request=self.opener or urllib.request.build_opener(_NoRedirect()).open
            try:
                with open_request(req,timeout=8) as response:
                    status=response.status;payload=response.read(32769)
                    if len(payload)>32768:raise ValueError()
                    body=json.loads(payload,object_pairs_hook=unique)
            except urllib.error.HTTPError as error:
                status=error.code;body=None;error.close()
            if not self.authority.current():return HttpResponse(0)
            return HttpResponse(status,body)
        except Exception:return HttpResponse(0)

    def busy(self,calendar,professional,unit,start,end):
        b=self.authority.binding
        if (calendar,professional,unit)!=(b['calendar_id'],b['professional_id'],b['unit_id']):raise PermissionError()
        _,credential=self.authority.snapshot()
        before=self.authority.clock()
        # Reuse the existing complete/paginated BUSY parser. This adapter
        # supplies the explicitly authorized WRITE-vault token solely to GET.
        result=fetch_google_busy_snapshot(calendar_id=calendar,professional_id=professional,unit_id=unit,
            period_start=start,period_end=end,bearer_token=credential.access_token,fetched_at=before)
        if not self.authority.current():raise PermissionError()
        result.require_fresh(now=self.authority.clock(),max_age=timedelta(seconds=30))
        return result
