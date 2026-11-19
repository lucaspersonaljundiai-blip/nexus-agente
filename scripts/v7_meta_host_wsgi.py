"""Explicit Render entry point; disabled unless the private V7 flag is set."""
import os
from .v7_questionnaire_wsgi import build_application, response
from .v6_meta_ingress_host_wsgi import V6MetaWebhookApplication


class V7HostApplication:
    """Keep the approved callback and static privacy URL across the upgrade."""
    def __init__(self, env):
        self.env = env
        self.v7 = build_application(env)
        self.v6 = V6MetaWebhookApplication(env)

    def __call__(self, environ, start):
        if environ.get('PATH_INFO') == '/privacidade':
            from .v6_public_privacy import privacy_response
            return privacy_response(self.env,environ,start)
        if environ.get('PATH_INFO') == '/healthz' and environ.get('REQUEST_METHOD') == 'GET':
            return response(start,'200 OK','V7_CODE_PRESENT_NOT_OPERATIONAL_PROOF')
        if 'NEXUS_META_PILOT_ENABLED' in self.env:
            return self.v7(environ,start)
        if self.env.get('NEXUS_V7_META_INGRESS_ENABLED') == 'YES':
            request = dict(environ)
            # Preserve the already verified Meta callback and exclusive-line
            # check. No new subscription or permission is needed for routing.
            if request.get('PATH_INFO') == '/webhooks/whatsapp/v6':
                request['PATH_INFO'] = '/webhooks/whatsapp/v7'
            return self.v7(request,start)
        return self.v6(environ,start)


application = V7HostApplication(os.environ)
