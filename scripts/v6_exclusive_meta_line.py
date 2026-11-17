"""Private live verification of the transferred V6-only Meta test line.

No effects on import/construction. Every check reads the two pinned Meta
edges afresh; it never edits subscriptions, sends, retries, or logs responses.
The first-party DevX app is retained. A legacy/custom extra app fails closed.
"""
from datetime import datetime, timezone, timedelta
import json
import re
import urllib.request

from nexus_integrado.nexus_adaptacao.operator_whatsapp_send import _NoRedirect

WABA = '3490306064464716'
PHONE = '1368227223044885'
APP = '2509900062834922'
DEVX = '2202427980234937'
CALLBACK = 'https://nexus-v6-standby-teste.onrender.com/webhooks/whatsapp/v6'


def _pairs(items):
    if len(dict(items)) != len(items): raise ValueError()
    return dict(items)


class V6ExclusiveMetaLine:
    def __init__(self, *, access_token, graph_version, clock=None,
                 opener=None, enabled=False):
        if (type(access_token) is not str or not 32 <= len(access_token) <= 8192
                or any(not 33 <= ord(c) <= 126 for c in access_token)
                or type(graph_version) is not str
                or not re.fullmatch(r'v[0-9]{1,2}\.[0-9]{1,2}', graph_version)
                or type(enabled) is not bool
                or clock is not None and not callable(clock)
                or opener is not None and not callable(opener)):
            raise PermissionError('Private V6 line verification unavailable')
        self._token, self._version = access_token, graph_version
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._opener, self._enabled = opener, enabled

    def __repr__(self):
        return 'V6ExclusiveMetaLine(<private configuration>)'

    def _get(self, edge):
        if edge not in ('subscribed_apps', 'phone_numbers'):
            raise ValueError()
        request = urllib.request.Request(
            'https://graph.facebook.com/'+self._version+'/'+WABA+'/'+edge,
            headers={'Authorization':'Bearer '+self._token,
                     'Accept':'application/json'}, method='GET')
        opener = self._opener or urllib.request.build_opener(_NoRedirect()).open
        with opener(request, timeout=5) as response:
            if response.status != 200: raise ValueError()
            raw = response.read(32769)
            if len(raw) > 32768: raise ValueError()
            result = json.loads(raw, object_pairs_hook=_pairs)
        # Pagination/extra metadata cannot hide another subscription/phone.
        if type(result) is not dict or set(result)-{'data','paging'} or 'data' not in result:
            raise ValueError()
        if 'paging' in result:
            paging = result['paging']
            if type(paging) is not dict or set(paging)-{'cursors'}:
                raise ValueError()
        if type(result['data']) is not list:
            raise ValueError()
        return result['data']

    def verify(self, *, access_token, graph_version, phone_number_id):
        """No cached attestation or caller-supplied boolean can admit SEND."""
        try:
            if (self._enabled is not True or access_token != self._token
                    or graph_version != self._version or phone_number_id != PHONE):
                return False
            before = self._clock()
            if type(before) is not datetime or before.tzinfo is None:
                return False
            rows = self._get('subscribed_apps')
            ids = []
            for row in rows:
                if type(row) is not dict: return False
                metadata = row.get('whatsapp_business_api_data')
                if type(metadata) is not dict: return False
                ids.append(metadata.get('id'))
                if metadata.get('id') == APP and row.get('override_callback_uri') != CALLBACK:
                    return False
            if len(ids) != 2 or set(ids) != {APP,DEVX}:
                return False
            phones = self._get('phone_numbers')
            if len(phones) != 1 or type(phones[0]) is not dict or phones[0].get('id') != PHONE:
                return False
            after = self._clock()
            return (type(after) is datetime and after.tzinfo is not None
                    and before <= after <= before+timedelta(seconds=12))
        except Exception:
            return False
