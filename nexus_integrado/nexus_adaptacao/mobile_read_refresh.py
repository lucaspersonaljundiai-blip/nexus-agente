"""Opt-in mobile READ wiring; reuse the guarded in-memory refresh implementation.

No database provisioning, credential writes or provider I/O on construction.
Configuration changes fail closed until process restart; a failed/uncertain
exchange must not lose its existing hold by reconstructing the factory.
"""
from threading import RLock

_lock = RLock()
_factory = None
_configuration = None


def _snapshot(env):
    return tuple(sorted((key, value) for key, value in env.items()
                        if key.startswith('NEXUS_') or key == 'RENDER_EXTERNAL_HOSTNAME'))


def build_refresh_reader(oauth, *, env):
    global _factory, _configuration
    from .google_host_read_reader import OperatorReadReaderFactory
    from .google_read_refresh_pg import GoogleReadTokenExchange
    from .google_readonly import _http_get_json

    with _lock:
        if (env.get('NEXUS_GOOGLE_READ_REFRESH_ENABLED') != '1'
                or env.get('NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED') != '1'
                or env.get('NEXUS_OPERATOR_PILOT_REFRESH_ENABLED') == '1'):
            raise PermissionError('Mobile READ refresh disabled')
        snapshot = _snapshot(env)
        if _configuration is not None and snapshot != _configuration:
            raise PermissionError('Mobile READ configuration changed; restart required')
        if _factory is None:
            def guard():
                if _snapshot(env) != snapshot:
                    raise PermissionError('Mobile READ configuration changed')

            def page_loader(url, headers):
                guard()
                result = _http_get_json(url, headers)
                guard()
                return result

            exchange = GoogleReadTokenExchange(
                client_id=env['NEXUS_GOOGLE_CLIENT_ID'],
                client_secret=env['NEXUS_GOOGLE_CLIENT_SECRET'], guard=guard)
            factory = OperatorReadReaderFactory(page_loader=page_loader,
                                               exchange=exchange, guard=guard)
            guard()
            _configuration, _factory = snapshot, factory
        return _factory(oauth)
