"""Local-only history read contract. No database provisioning or runtime mount.

PatientHistoryStore's field vocabulary is reused, never its SQLite store or
role-only HistoryPrincipal. DTOs do NOT authenticate anyone. Trusted adapters
must resolve identity/assignment/consent from persistent sources under the
caller's transaction locks; source and authority must share that transaction.
"""
from dataclasses import dataclass
from datetime import datetime,timezone
from typing import Protocol
import re
from .patient_history import CONTEXT_KINDS

PURPOSE='professional_history_read'
FIELDS=frozenset(CONTEXT_KINDS-{'nota_prontuario'})
SOURCES=frozenset(('paciente','profissional'))

class HistoryUnavailable(PermissionError):pass

@dataclass(frozen=True,repr=False)
class HistoryScope:
    clinic: str
    professional: str
    doctor_contact: str
    patient_ref: str
    purpose: str=PURPOSE

@dataclass(frozen=True,repr=False)
class HistoryRequest:
    scope: HistoryScope
    fields: frozenset[str]
    limit: int=20

@dataclass(frozen=True,repr=False)
class HistoryAuthorization:
    scope: HistoryScope
    fields: frozenset[str]
    appointment_refs: frozenset[str]
    assignment_ref: str
    consent_ref: str
    revision: int
    valid_from: datetime
    valid_until: datetime
    authorized: bool=False
    consent_confirmed: bool=False

@dataclass(frozen=True,repr=False)
class HistoryEntry:
    clinic: str
    professional: str
    patient_ref: str
    appointment_ref: str
    entry_ref: str
    field: str
    content: str
    source: str
    occurred_at: datetime

@dataclass(frozen=True,repr=False)
class HistoryItem:
    field: str
    content: str
    source: str
    occurred_at: datetime

@dataclass(frozen=True,repr=False)
class HistoryView:
    items: tuple[HistoryItem,...]
    as_of: datetime
    notice: str='Historico de relatos registrados; separado do briefing atual. Nao e diagnostico nem prontuario validado.'

class HistorySource(Protocol):
    def available_in_transaction(self,cursor)->bool: ...
    def read_in_transaction(self,cursor,request:HistoryRequest,authorization:HistoryAuthorization,*,limit:int)->tuple[HistoryEntry,...]: ...

class UnavailableHistorySource:
    """Default adapter: missing persistent source is unavailable, NOT no history."""
    def available_in_transaction(self,cursor):return False
    def read_in_transaction(self,*args,**kwargs):raise HistoryUnavailable('Scoped history unavailable')

def _id(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',value) is not None

def _aware(value):
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None

def _fields(value):
    return type(value) is frozenset and bool(value) and value<=FIELDS

def _request(request):
    if type(request) is not HistoryRequest or type(request.scope) is not HistoryScope:raise ValueError()
    scope=request.scope
    if (scope.purpose!=PURPOSE or not all(_id(v) for v in (scope.clinic,scope.professional,scope.patient_ref))
            or type(scope.doctor_contact) is not str or re.fullmatch('[0-9a-f]{64}',scope.doctor_contact) is None
            or not _fields(request.fields) or type(request.limit) is not int or not 1<=request.limit<=50):raise ValueError()

def _grant(grant,request,now):
    if (type(grant) is not HistoryAuthorization or grant.scope!=request.scope
            or grant.authorized is not True or grant.consent_confirmed is not True
            or not _fields(grant.fields) or not request.fields<=grant.fields
            or type(grant.appointment_refs) is not frozenset or not grant.appointment_refs
            or len(grant.appointment_refs)>1000 or not all(_id(v) for v in grant.appointment_refs)
            or not _id(grant.assignment_ref) or not _id(grant.consent_ref)
            or type(grant.revision) is not int or grant.revision<1
            or not _aware(grant.valid_from) or not _aware(grant.valid_until)
            or not grant.valid_from<=now<grant.valid_until):raise ValueError()

class ScopedHistoryReader:
    def __init__(self,*,authorize,source=None,clock=lambda:datetime.now(timezone.utc),enabled=False):
        if not callable(authorize) or not callable(clock) or type(enabled) is not bool:raise ValueError('Protected history dependencies required')
        self.authorize=authorize;self.source=source if source is not None else UnavailableHistorySource()
        self.clock=clock;self.enabled=enabled
    def __repr__(self):return 'ScopedHistoryReader(<protected>)'
    def read_in_transaction(self,cursor,request):
        """Caller owns commit/rollback; no cache, network, log or audit export.

        authorize MUST validate the authenticated principal, explicit patient
        association, purpose, field scopes and current consent on this cursor.
        It must retain the relevant locks through caller COMMIT. Checking a
        role string or simply echoing the supplied scope is NOT an adapter.
        source must query only this patient/professional/clinic and allowed
        appointments/fields, with deterministic order and SQL LIMIT limit+1.
        Returned rows are checked again; inconsistent/overfull reads fail closed.
        """
        try:
            if not self.enabled or cursor.connection.autocommit is not False:raise ValueError()
            _request(request)
            cursor.execute('SHOW transaction_isolation')
            if cursor.fetchone()!=('read committed',):raise ValueError()
            now=self.clock()
            if not _aware(now):raise ValueError()
            grant=self.authorize(cursor,request);_grant(grant,request,now)
            if self.source.available_in_transaction(cursor) is not True:raise ValueError()
            rows=self.source.read_in_transaction(cursor,request,grant,limit=request.limit+1)
            if type(rows) is not tuple or len(rows)>request.limit:raise ValueError()
            seen=set();items=[]
            for row in rows:
                if (type(row) is not HistoryEntry
                        or (row.clinic,row.professional,row.patient_ref)!=(request.scope.clinic,request.scope.professional,request.scope.patient_ref)
                        or row.appointment_ref not in grant.appointment_refs or not _id(row.entry_ref)
                        or row.entry_ref in seen or row.field not in request.fields or row.source not in SOURCES
                        or type(row.content) is not str or not row.content.strip() or len(row.content)>500
                        or not _aware(row.occurred_at) or row.occurred_at>now):raise ValueError()
                seen.add(row.entry_ref)
                items.append(HistoryItem(row.field,row.content,row.source,row.occurred_at))
            # Revocation/expiry/change during a slow source read must not return data.
            after=self.clock()
            if not _aware(after) or after<now:raise ValueError()
            current=self.authorize(cursor,request);_grant(current,request,after)
            if current!=grant:raise ValueError()
            items.sort(key=lambda item:(item.occurred_at,item.field,item.source))
            return HistoryView(tuple(items),after)
        except Exception:
            raise HistoryUnavailable('Scoped history unavailable') from None
