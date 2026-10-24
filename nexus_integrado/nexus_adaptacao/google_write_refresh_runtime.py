"""Unrouted, default-off host composition for explicitly permitted WRITE refresh.

No automatic/background refresh, credentials, policy approvals or deployment.
Existing WRITE mappings are binding configuration only, never refresh authority.
Reuses enrollment's private config/custody without constructing its exchange core
or fetching certificates. Construction is not readiness or provider connectivity.
"""
from datetime import datetime, timezone
from types import MappingProxyType

from .google_oauth_write_refresh import GoogleWriteCredentialRefresh,WriteRefreshRejected,bounded_refresh_post
from .google_write_enrollment_runtime import _write_custody


class _ConfiguredWriteRefresh:
    def __init__(self,resolver,cores):
        self._resolve=resolver
        self._cores=MappingProxyType(dict(cores))
    def __repr__(self):return 'ConfiguredWriteRefresh(<private dependencies>, no_grant=True)'
    def refresh(self,environ):
        """Trusted host call only; core repeats session/policy checks before I/O."""
        try:
            context=self._resolve(environ)
            core=self._cores[(context.operator_id,context.clinic_id,
                context.calendar_id,context.expected_google_account)]
            return core.refresh(environ)
        except Exception:
            raise WriteRefreshRejected('WRITE refresh unavailable; reconcile before retry') from None


def build_write_credential_refresh(env,*,enabled=False,connect=None,
        post=bounded_refresh_post,clock=lambda:datetime.now(timezone.utc)):
    """Two explicit gates; no enrollment/CREATE flags used as refresh permission.

    Takes a private config snapshot: host must rebuild on configuration changes.
    Same existing NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON supplies exact binding/scope;
    enrollment_reference is not authority and is not used for rotation. Every
    operation still requires fresh protected refresh_authorized policy, original
    client binding, current browser-bound session and the reviewed CAS protocol.
    No owner/headless contract is introduced. No certificates or DB are fetched.
    """
    try:
        if (type(env) is not dict or type(enabled) is not bool or enabled is not True
                or env.get('NEXUS_GOOGLE_WRITE_REFRESH_ENABLED')!='1'):
            raise ValueError()
        if not callable(post) or not callable(clock):raise ValueError()
        mappings,resolver,client,policies,vault=_write_custody(dict(env),connect=connect,clock=clock)
        cores={binding:GoogleWriteCredentialRefresh(resolve_operator=resolver,
            policy_repository=policies,credential_vault=vault,client=client,
            scope=scope,expected_binding=binding,clock=clock,post=post,enabled=True)
            for binding,(scope,_reference) in mappings.items()}
        return _ConfiguredWriteRefresh(resolver,cores)
    except Exception:
        raise ValueError('WRITE refresh configuration unavailable') from None
