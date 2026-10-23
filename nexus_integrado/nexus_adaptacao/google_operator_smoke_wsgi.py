"""Credential-free liveness entrypoint. NEVER enables login or Calendar.

No secret discovery, provider/database initialization or network call. Only two
non-secret environment names are read; their values are never echoed unchecked.
This application is a deployment smoke target, not the operational runtime.
"""
import os
import re

from .google_oauth_backend_http import _response

_COMMIT=re.compile(r'[0-9a-f]{40}\Z')
_CLOSED_PATHS=frozenset(('/operator/login','/operator/login/start',
    '/operator/login/callback','/operator/callback','/oauth/google/start',
    '/oauth/google/callback'))


def application(environ,start_response):
    """Liveness is not readiness; all identity/provider functionality stays off."""
    path=environ.get('PATH_INFO') if type(environ) is dict else None
    method=environ.get('REQUEST_METHOD') if type(environ) is dict else None
    if path=='/healthz':
        if method not in ('GET','HEAD'):
            return _response(start_response,'405 Method Not Allowed',
                {'error':'method_not_allowed'},[('Allow','GET, HEAD')])
        raw=os.environ.get('RENDER_GIT_COMMIT','')
        commit=raw if _COMMIT.fullmatch(raw) else 'unavailable'
        off=os.environ.get('NEXUS_OPERATOR_SMOKE_MODE','off')=='off'
        body=_response(start_response,'200 OK' if off else '503 Service Unavailable',
            {'service':'nexus-operator-smoke','commit':commit,
             'mode':'off','configuration_valid':off,'login_enabled':False,
             'calendar_enabled':False,'google_connected':False,
             'production_ready':False})
        return [] if method=='HEAD' else body
    if path in _CLOSED_PATHS:
        return _response(start_response,'503 Service Unavailable',
            {'error':'operator_integration_disabled','login_enabled':False,
             'calendar_enabled':False,'google_connected':False})
    return _response(start_response,'404 Not Found',{'error':'not_found'})
