"""Post-enrollment Google consent on localhost using the existing operator session."""
import os
import json
from psycopg.conninfo import conninfo_to_dict

from .google_integration_runtime import GoogleIntegrationRuntime
from .google_operator_ceremony import _reply
from .google_operator_login_ui import LOGIN_UI_ROUTES
from .google_read_consent_ui import READ_UI_ROUTES
from .google_write_enrollment_http import WRITE_ENROLLMENT_ROUTES

DSN_SETTING = 'NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'
_REQUIRED = {'NEXUS_GOOGLE_OAUTH_ENABLED', 'NEXUS_GOOGLE_ORIGIN', 'NEXUS_GOOGLE_CLIENT_ID',
             'NEXUS_GOOGLE_CLIENT_SECRET', 'NEXUS_GOOGLE_ENCRYPTION_KEY_B64', 'NEXUS_GOOGLE_INDEX_KEY_B64',
             'NEXUS_GOOGLE_BINDINGS_JSON', DSN_SETTING}
ROUTES = (frozenset(READ_UI_ROUTES) - {'/operator/calendar/read/check'}) | frozenset(WRITE_ENROLLMENT_ROUTES) | frozenset(LOGIN_UI_ROUTES) | {
    '/operator/login', '/operator/login/start', '/operator/login/callback', '/oauth/google/callback'}


def application_factory():
    env = {key:value for key,value in os.environ.items() if key.startswith('NEXUS_')}
    allowed = _REQUIRED | {'NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED'}
    write = env.get('NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED', '0')
    if write == '1':
        allowed.add('NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON')
    if (env.keys() - allowed or not all(env.get(key) for key in _REQUIRED) or
            env['NEXUS_GOOGLE_OAUTH_ENABLED'] != '1' or env['NEXUS_GOOGLE_ORIGIN'] != 'https://localhost' or
            write not in ('', '0', '1') or (write == '1' and not env.get('NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON'))):
        raise ValueError('Isolated calendar consent configuration required')
    try:
        conn = conninfo_to_dict(env[DSN_SETTING])
        permitted = {'user','password','host','port','dbname','sslmode','require_auth',
                     'sslrootcert','sslcert','sslkey','connect_timeout'}
        if (conn.keys() - permitted or conn.get('user') != 'nexus_pilot_runtime_v1'
                or conn.get('host') not in ('localhost','127.0.0.1','::1')
                or not conn.get('password') or not conn.get('dbname')
                or conn.get('sslmode') not in ('require','verify-ca','verify-full')
                or conn.get('require_auth') != 'scram-sha-256'):
            raise ValueError()
    except Exception:
        raise ValueError('Local restricted PostgreSQL required') from None
    try:
        rows = json.loads(env['NEXUS_GOOGLE_BINDINGS_JSON'])
        if (type(rows) is not list or len(rows) != 1 or type(rows[0]) is not list or len(rows[0]) != 4
                or not all(type(value) is str and value for value in rows[0])):
            raise ValueError()
        if write == '1':
            from .google_write_enrollment_runtime import _configuration
            mappings, _, _, _ = _configuration(env, DSN_SETTING)
            if set(mappings) != {tuple(rows[0])}:
                raise ValueError()
    except Exception:
        raise ValueError('One matching operator and calendar binding required') from None
    runtime = GoogleIntegrationRuntime(env, dsn_setting=DSN_SETTING, manual_read_check=False)

    def application(environ, start_response):
        if environ.get('wsgi.url_scheme') != 'https' or environ.get('HTTP_HOST') != 'localhost':
            return _reply(start_response, '400 Bad Request', {'error':'invalid_origin'})
        path = environ.get('PATH_INFO')
        if path == '/healthz' and environ.get('REQUEST_METHOD') == 'GET':
            return _reply(start_response, '200 OK', {'alive':True, 'production_ready':False})
        if path not in ROUTES:
            return _reply(start_response, '404 Not Found', {'error':'not_found'})
        return runtime(environ, start_response)
    return application
