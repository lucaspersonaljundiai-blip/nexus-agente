"""Default-off host-callable WRITE enrollment composition; NO public routes.

Requires separately approved enrollment-only policy with exact prebound vault
reference, current authenticated session and explicit caller enablement. No admin
policy mutation or CREATE authorization is performed. An acknowledged credential
still needs a distinct, independently authorized CREATE policy update. Actual
consent provenance/ACLs and DB deployment remain external prerequisites.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from hashlib import sha256
from base64 import urlsafe_b64encode
import secrets
from urllib.parse import urlencode,urlsplit

from .google_gate import CalendarScope
from .google_oauth_identity import GoogleIdentityVerifier
from .google_oauth_official_exchange import GoogleWebClientSecret
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_write_exchange import (ClaimedWriteOAuthIntent,WriteEnrollmentBinding,
    WRITE_PURPOSE,WRITE_SCOPES,_aware,_validate_enrollment_binding,exchange_and_verify_write_code)
from .google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore
from .google_oauth_write_vault_pg import PostgresWriteCredentialVault,WriteStorageReceipt
from .google_write_policy_pg import PostgresWritePolicyRepository,CurrentWritePolicy


class WriteEnrollmentRejected(PermissionError):pass


@dataclass(frozen=True,repr=False)
class WriteEnrollmentStart:
    authorization_url: str = field(repr=False)
    expires_at: object
    def __repr__(self):return 'WriteEnrollmentStart(<redacted>, write_authorized=False)'


class GoogleWriteEnrollment:
    """Host orchestration only, not a browser endpoint or consent administrator.

    scope/enrollment_reference are server configuration, not callback fields.
    Begin requires exact-origin POST+CSRF; completion consumes bound one-use state.
    Fresh session/policy checks surround durable claim, token exchange and vault
    storage. They are not a distributed transaction with Google/admin changes.
    No automatic retry; unknown claims/storage require private reconciliation.
    """
    def __init__(self,*,resolve_operator,policy_repository,intent_store,credential_vault,
                 client,identity_verifier,flow_factory,clock,scope,enrollment_reference,enabled=False,expected_binding=None):
        if (type(resolve_operator) is not GoogleOAuthOperatorSessionResolver
                or type(policy_repository) is not PostgresWritePolicyRepository
                or type(intent_store) is not PostgresWriteOAuthIntentStore
                or type(credential_vault) is not PostgresWriteCredentialVault
                or type(client) is not GoogleWebClientSecret
                or type(identity_verifier) is not GoogleIdentityVerifier
                or identity_verifier.client_id!=client.client_id
                or type(scope) is not CalendarScope or type(enabled) is not bool
                or not callable(flow_factory) or not callable(clock)
                or type(enrollment_reference) is not str or not 1<=len(enrollment_reference)<=250
                or any(not 33<=ord(c)<=126 for c in enrollment_reference)):
            raise ValueError('Explicit WRITE enrollment dependencies required')
        if expected_binding is not None and (type(expected_binding) is not tuple or len(expected_binding)!=4
                or any(type(value) is not str or not 1<=len(value)<=512 for value in expected_binding)):
            raise ValueError('Exact server WRITE binding required')
        if len({policy_repository._storage.name, intent_store._storage.name,
                credential_vault._storage.name}) != 1:
            raise ValueError('Matching WRITE storage profiles required')
        self._expected_binding=expected_binding
        parsed=urlsplit(client.redirect_uri)
        if resolve_operator._host!=parsed.netloc:raise ValueError('Matching WRITE enrollment origin required')
        self._resolve,self._policy,self._intents,self._vault=resolve_operator,policy_repository,intent_store,credential_vault
        self._client,self._identity,self._flow,self._clock=client,identity_verifier,flow_factory,clock
        self._scope,self._reference,self._enabled=scope,enrollment_reference,enabled
        self._origin='https://'+parsed.netloc
    def __repr__(self):return 'GoogleWriteEnrollment(<trusted dependencies>, no_CREATE_activation=True)'

    def _binding(self,policy):
        value=WriteEnrollmentBinding(self._reference,self._scope.professional_id,self._scope.unit_id,
            policy.policy_ref,policy.revision,policy.consent_ref,policy.credential_ref)
        _validate_enrollment_binding(value)
        return value

    def _current(self,environ,*,previous,context=None,policy=None):
        current=self._resolve(environ)
        if self._expected_binding is not None and self._expected_binding!=(current.operator_id,current.clinic_id,
                current.calendar_id,current.expected_google_account):raise ValueError()
        candidate=self._policy.load_policy(current,professional_id=self._scope.professional_id,unit_id=self._scope.unit_id)
        if self._resolve(environ)!=current:raise ValueError()
        now=_aware(self._clock())
        if (type(candidate) is not CurrentWritePolicy or now<previous
                or now>=min(current.expires_at,candidate.valid_until,
                            _aware(self._identity.certificates_valid_until))
                or current.calendar_id!=self._scope.calendar_id
                or (candidate.operator_id,candidate.clinic_id,candidate.calendar_id,candidate.google_account,
                    candidate.professional_id,candidate.unit_id)!=(current.operator_id,current.clinic_id,
                    current.calendar_id,current.expected_google_account,self._scope.professional_id,self._scope.unit_id)
                or candidate.write_enrollment_authorized is not True
                or candidate.clinic_write_consented is not True or candidate.create_authorized is not False
                or candidate.paused is not False or candidate.revoked is not False
                or (context is not None and context!=current) or (policy is not None and policy!=candidate)
                or candidate.credential_ref!=self._vault.preview_credential_reference(current,enrollment_reference=self._reference)):
            raise ValueError()
        self._binding(candidate)
        return current,candidate,now

    def check_enrollment_authorization(self,environ):
        """Current context after enrollment-policy check; no intent/token/provider.

        Used only to bootstrap first-party CSRF. A future begin/complete must
        independently repeat authorization; this return value is not a grant.
        """
        try:
            if not self._enabled:raise ValueError()
            context,_,_=self._current(environ,previous=_aware(self._clock()))
            return context
        except Exception:
            raise WriteEnrollmentRejected('WRITE enrollment unavailable; do not retry uncertain operations') from None

    def begin(self,environ):
        """Persist bound intent and ACK before releasing consent URL; no Google I/O."""
        try:
            if not self._enabled:raise ValueError()
            started=_aware(self._clock())
            if (environ.get('REQUEST_METHOD')!='POST' or environ.get('HTTP_ORIGIN')!=self._origin
                    or environ.get('QUERY_STRING','') or environ.get('HTTP_TRANSFER_ENCODING')
                    or environ.get('CONTENT_LENGTH','0') not in ('','0')):raise ValueError()
            context,policy,checked=self._current(environ,previous=started)
            csrf=environ.get('HTTP_X_CSRF_TOKEN')
            if (type(csrf) is not str or not 1<=len(csrf)<=512
                    or not secrets.compare_digest(csrf.encode(),context.csrf_token.encode())):raise ValueError()
            deadline=min(context.expires_at,policy.valid_until,checked+timedelta(minutes=10),
                         _aware(self._identity.certificates_valid_until))
            state=secrets.token_urlsafe(32);pkce=secrets.token_urlsafe(64);nonce=secrets.token_urlsafe(32)
            intent=ClaimedWriteOAuthIntent(context,state,pkce,nonce,self._client.client_id,
                self._client.redirect_uri,deadline,WRITE_SCOPES,WRITE_PURPOSE,self._binding(policy))
            self._intents.store_intent(intent)
            _,_,fresh=self._current(environ,previous=checked,context=context,policy=policy)
            if fresh>=deadline:raise ValueError()
            challenge=urlsafe_b64encode(sha256(pkce.encode('ascii')).digest()).rstrip(b'=').decode()
            params=dict(client_id=self._client.client_id,redirect_uri=self._client.redirect_uri,
                response_type='code',scope=' '.join(WRITE_SCOPES),state=state,nonce=nonce,
                code_challenge=challenge,code_challenge_method='S256',access_type='offline',
                prompt='consent',include_granted_scopes='false')
            return WriteEnrollmentStart('https://accounts.google.com/o/oauth2/v2/auth?'+urlencode(params),deadline)
        except Exception:
            raise WriteEnrollmentRejected('WRITE enrollment unavailable; do not retry uncertain operations') from None

    def complete(self,environ,raw_callback_query):
        """Verified exchange -> exact claimed metadata -> storage ACK, never CREATE."""
        try:
            if not self._enabled:raise ValueError()
            started=_aware(self._clock())
            if (environ.get('REQUEST_METHOD')!='GET'
                    or environ.get('HTTP_ORIGIN') not in (None,self._origin)):raise ValueError()
            context,policy,checked=self._current(environ,previous=started)
            claimed=[]
            def recheck():
                nonlocal checked
                _,_,checked=self._current(environ,previous=checked,context=context,policy=policy)
            def claim(**args):
                recheck()
                intent=self._intents.claim_write_intent(**args)
                if (intent.enrollment_binding is None or intent.enrollment_binding!=self._binding(policy)
                        or intent.context!=context):raise ValueError()
                recheck();claimed.append(intent)
                return intent
            def factory(*args,**kwargs):
                flow=self._flow(*args,**kwargs)
                original=flow.fetch_token
                def guarded_fetch(**params):
                    recheck()  # factory/session/DB work may have blocked
                    # This wrapper performs I/O AFTER the exchange core's last
                    # clock check. Do not cross the consumed intent deadline.
                    if len(claimed)!=1 or checked>=min(claimed[0].expires_at,
                            _aware(self._identity.certificates_valid_until)):raise ValueError()
                    return original(**params)
                flow.fetch_token=guarded_fetch
                return flow
            tokens=exchange_and_verify_write_code(context=context,raw_callback_query=raw_callback_query,
                client=self._client,identity_verifier=self._identity,claim_write_intent=claim,
                flow_factory=factory,clock=self._clock,enabled=True)
            if len(claimed)!=1:raise ValueError()
            recheck()
            if checked>=claimed[0].expires_at:raise ValueError()
            # Use the persisted/claimed reference, never a browser field or a
            # newly inferred reference after exchange.
            receipt=self._vault.store_verified(tokens,context=context,
                enrollment_reference=claimed[0].enrollment_binding.enrollment_reference)
            if (type(receipt) is not WriteStorageReceipt or receipt.storage_acknowledged is not True
                    or receipt.credential_ref!=claimed[0].enrollment_binding.credential_ref):raise ValueError()
        except Exception:
            raise WriteEnrollmentRejected('WRITE enrollment unavailable; do not retry uncertain operations') from None
        try:
            recheck()
            if checked>=claimed[0].expires_at:raise ValueError()
            return receipt
        except Exception:
            # Storage was already acknowledged. Do not lie about that result if
            # policy/session expired or changed during/after commit. No grant.
            return WriteStorageReceipt(receipt.credential_ref,True,True)
