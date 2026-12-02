"""Keep the free-tier receptor awake so no inbound WhatsApp message hits a cold start.

The receptor (Render free web service) sleeps after ~15 minutes without traffic;
a webhook that arrives during the wake-up can be lost. The always-on worker
calls the receptor's public root URL on a timer. The call carries no data, no
credentials and no patient information, and its result is ignored.
"""
import threading
from urllib.parse import urlsplit
import urllib.request

INTERVAL_SECONDS = 540
TIMEOUT_SECONDS = 15


def valid_url(value):
    """Only an https Render URL with no credentials, port, query or fragment."""
    if type(value) is not str or not 0 < len(value) <= 200:
        return False
    try:
        parts = urlsplit(value)
        return (parts.scheme == 'https' and parts.hostname is not None
                and parts.hostname.endswith('.onrender.com') and parts.username is None
                and parts.password is None and parts.port is None and not parts.query
                and not parts.fragment and parts.path in ('', '/'))
    except ValueError:
        return False


def ping(url, opener=urllib.request.urlopen):
    """One unauthenticated GET; every failure is swallowed (the receptor may be waking)."""
    if not valid_url(url):
        return False
    try:
        request = urllib.request.Request(url, method='GET', headers={'User-Agent': 'nexus-keepalive'})
        with opener(request, timeout=TIMEOUT_SECONDS):
            return True
    except Exception:
        # HTTP 404 on / still proves the instance is awake.
        return False


def start(stop, env, *, opener=urllib.request.urlopen, interval=INTERVAL_SECONDS):
    """Start a daemon thread when NEXUS_V8_KEEPALIVE_URL is a valid Render URL; else return None."""
    url = env.get('NEXUS_V8_KEEPALIVE_URL')
    if not valid_url(url):
        return None

    def loop():
        while not stop.is_set():
            ping(url, opener)
            stop.wait(interval)

    thread = threading.Thread(target=loop, name='v8-keepalive', daemon=True)
    thread.start()
    return thread
