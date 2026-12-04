"""Explicit Render entry point; disabled unless the private V7 flag is set."""
import os
from .v7_questionnaire_wsgi import build_application, response
from .v6_meta_ingress_host_wsgi import V6MetaWebhookApplication


class V7HostApplication:
    """Keep the approved callback and static privacy URL across the upgrade."""
    def __init__(self, env):
        self.env = env
        if env.get('NEXUS_V8_MULTI_PATIENT') == 'YES' and env.get('NEXUS_V8_SESSION_INGRESS_ENABLED') == 'YES':
            from .v8_apply_multi_unrouted import require_schema
            from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write
            require_schema(lambda: connect_v6_write(env['NEXUS_V6_INGRESS_DATABASE_URL']))
        self.v7 = build_application(env)
        self.v6 = V6MetaWebhookApplication(env)
        from .v8_session_wsgi import build_session_application
        self.v8_session = build_session_application(env)

    def __call__(self, environ, start):
        if environ.get('PATH_INFO') == '/privacidade':
            from .v6_public_privacy import privacy_response
            return privacy_response(self.env,environ,start)
        if environ.get('PATH_INFO') == '/healthz' and environ.get('REQUEST_METHOD') == 'GET':
            return response(start,'200 OK','V7_CODE_PRESENT_NOT_OPERATIONAL_PROOF')
        if self.env.get('NEXUS_V8_SESSION_INGRESS_ENABLED') == 'YES':
            request = dict(environ)
            if request.get('PATH_INFO') == '/webhooks/whatsapp/v6':
                request['PATH_INFO'] = '/webhooks/whatsapp/v8'
            return self.v8_session(request, start)
        if self.env.get('NEXUS_V7_META_INGRESS_ENABLED') == 'YES':
            request = dict(environ)
            # Preserve the already verified Meta callback and exclusive-line
            # check. No new subscription or permission is needed for routing.
            if request.get('PATH_INFO') == '/webhooks/whatsapp/v6':
                request['PATH_INFO'] = '/webhooks/whatsapp/v7'
            return self.v7(request,start)
        return self.v6(environ,start)


application = V7HostApplication(os.environ)
