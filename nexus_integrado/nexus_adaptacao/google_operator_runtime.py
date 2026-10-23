"""Explicit operator-login composition, NOT an activated Render deployment.

Import exposes only a 503 WSGI application. The factory performs no I/O, secret
discovery, key generation, migration or enrollment. An independently approved
host must supply real client, certificate refresh, exclusive bounded PostgreSQL
connections, cipher/index keys and any supervised bootstrap record. A supplied
bootstrap object is not approval: the database must already contain its approved
row. A reviewed host may explicitly enable login; Calendar always remains off.

Do not point gunicorn at the factory. A future approved deployment entrypoint
must construct its dependencies securely and export the returned WSGI object.
It must establish trusted HTTPS/Host, reject duplicate raw headers, redact query,
cookie/token logs and provide rate limits, secret custody and schema lifecycle.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .google_oauth_official_exchange import GoogleWebClientSecret
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_pg_storage import EnvelopeCipher
from .google_operator_login import (
    GoogleLoginIdentityVerifier, GoogleOperatorLogin, SupervisedFirstAdmin,
    official_google_login_flow)
from .google_operator_login_http import GoogleOperatorLoginHTTP, application
from .google_operator_login_pg import PostgresOperatorLoginStore


class OperatorRuntimeRejected(ValueError):
    """Fixed diagnostic; no configuration or dependency exception disclosure."""


def _aware(value):
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True, repr=False)
class OperatorRuntime:
    """One shared persistent store; access to fields is trusted-host-only."""
    login_http: GoogleOperatorLoginHTTP
    session_resolver: GoogleOAuthOperatorSessionResolver
    storage: PostgresOperatorLoginStore
    constructed_at: datetime
    enabled: bool

    def __repr__(self):return 'OperatorRuntime(<explicit dependencies>)'

    def status(self):
        return {'login_enabled': self.enabled, 'calendar_enabled': False,
                'google_connected': False, 'human_login_verified': False,
                'production_ready': False, 'live_dependencies_verified': False}

    def __call__(self, environ, start_response):
        # No probe or automatic refresh here. Stale certificates must fail closed
        # even for the challenge route; approved host owns refresh/reconstruction.
        try:
            core=self.login_http.core
            now=core.clock()
            unavailable=(self.enabled is not True or core.enabled is not True
                    or self.login_http.enabled is not True or not _aware(now)
                    or now<self.constructed_at or now>=core.verifier.certificates_valid_until
                    or (self.login_http.bootstrap is not None
                        and now>=self.login_http.bootstrap.expires_at)
                    or type(environ) is not dict
                    or environ.get('PATH_INFO') not in ('/operator/login',
                        '/operator/login/start',self.login_http.callback_path))
        except Exception:
            unavailable=True
        # The WSGI server owns output failures; never catch them as config errors
        # or attempt a second response from the disabled/readiness boundary.
        if unavailable:
            return application(environ,start_response)
        return self.login_http(environ,start_response)


def build_operator_runtime(*, origin, client, identity_verifier, connect, cipher,
                           index_key, bootstrap=None, enabled=False,
                           flow_factory=official_google_login_flow,
                           clock=lambda:datetime.now(timezone.utc)):
    """Validate and wire actual adapters; enabled defaults False, never ambient.

    Construction proves structural compatibility only. It intentionally cannot
    prove schema/role/TLS, approval row, secret correctness or live Google access.
    Passing enabled=True is an explicit trusted-host action requiring separate
    operational authorization; tests may enable synthetic injected dependencies.
    No Calendar backend/grant is constructed or exposed by this factory.
    """
    try:
        if (type(client) is not GoogleWebClientSecret
                or type(identity_verifier) is not GoogleLoginIdentityVerifier
                or identity_verifier.client_id!=client.client_id
                or type(cipher) is not EnvelopeCipher or type(enabled) is not bool
                or not callable(connect) or not callable(flow_factory) or not callable(clock)
                or (bootstrap is not None and type(bootstrap) is not SupervisedFirstAdmin)):
            raise ValueError()
        before=clock()
        if (not _aware(before) or before>=identity_verifier.certificates_valid_until
                or (bootstrap is not None and before>=bootstrap.expires_at)):
            raise ValueError()
        store=PostgresOperatorLoginStore(connect,cipher,index_key=index_key)
        resolver=GoogleOAuthOperatorSessionResolver(origin=origin,
            load_session_by_digest=store.load_session_by_digest,clock=clock)
        redirect=urlsplit(client.redirect_uri)
        if origin!='https://'+redirect.netloc or resolver._host!=redirect.netloc:
            raise ValueError()
        core=GoogleOperatorLogin(client=client,verifier=identity_verifier,
            repository=store,flow_factory=flow_factory,clock=clock,enabled=enabled)
        http=GoogleOperatorLoginHTTP(core=core,browser_store=store,
            bootstrap=bootstrap,clock=clock,enabled=enabled)
        after=clock()
        if (not _aware(after) or after<before or after>=identity_verifier.certificates_valid_until
                or (bootstrap is not None and after>=bootstrap.expires_at)):
            raise ValueError()
        return OperatorRuntime(http,resolver,store,after,enabled)
    except Exception:
        raise OperatorRuntimeRejected('Operator runtime unavailable') from None
