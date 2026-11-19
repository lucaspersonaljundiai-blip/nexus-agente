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
from .nexus2_whatsapp import PilotMetaBinding

WABA = '3490306064464716'
PHONE = '1368227223044885'
APP = '2509900062834922'
DEVX = '2202427980234937'
CALLBACK = 'https://nexus-v6-standby-teste.onrender.com/webhooks/whatsapp/v6'
LEGACY_RECIPIENT = '5511995814886'
LEGACY_META = PilotMetaBinding(WABA, PHONE, APP, 'v27.0', CALLBACK, LEGACY_RECIPIENT, DEVX)


def _pairs(items):
    if len(dict(items)) != len(items): raise ValueError()
    return dict(items)


class V6ExclusiveMetaLine:
    def __init__(self, *, access_token, graph_version, clock=None,
                 opener=None, enabled=False, binding=LEGACY_META):
        if (type(access_token) is not str or not 32 <= len(access_token) <= 8192
                or any(not 33 <= ord(c) <= 126 for c in access_token)
                or type(graph_version) is not str
                or not re.fullmatch(r'v[0-9]{1,2}\.[0-9]{1,2}', graph_version)
                or type(binding) is not PilotMetaBinding
                or type(enabled) is not bool
                or clock is not None and not callable(clock)
                or opener is not None and not callable(opener)):
            raise PermissionError('Private V6 line verification unavailable')
        self._token, self._version = access_token, graph_version
        self.binding = binding
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._opener, self._enabled = opener, enabled

    @classmethod
    def from_env(cls, env):
        binding = PilotMetaBinding.from_env(env)
        token_name = 'NEXUS_META_ACCESS_TOKEN' if binding else 'NEXUS_V6_META_ACCESS_TOKEN'
        binding = binding or LEGACY_META
        return cls(access_token=env[token_name], graph_version=binding.version,
                   enabled=True, binding=binding)

    def verify_configured(self):
        return self.verify(access_token=self._token, graph_version=self._version,
                           phone_number_id=self.binding.phone_id)

    def transport_config(self):
        return dict(phone=self.binding.phone_id, version=self._version,
                    meta_token=self._token, recipient=self.binding.recipient)

    def __repr__(self):
        return 'V6ExclusiveMetaLine(<private configuration>)'

    def _get(self, edge):
        if edge not in ('subscribed_apps', 'phone_numbers'):
            raise ValueError()
        request = urllib.request.Request(
            'https://graph.facebook.com/'+self._version+'/'+self.binding.waba_id+'/'+edge,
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
            binding = self.binding
            if (self._enabled is not True or access_token != self._token
                    or graph_version != self._version or phone_number_id != binding.phone_id):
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
                if metadata.get('id') == binding.app_id and row.get('override_callback_uri') != binding.callback:
                    return False
            expected_apps = {binding.app_id}
            if binding.companion_app_id is not None:
                expected_apps.add(binding.companion_app_id)
            if len(ids) != len(expected_apps) or set(ids) != expected_apps:
                return False
            phones = self._get('phone_numbers')
            if len(phones) != 1 or type(phones[0]) is not dict or phones[0].get('id') != binding.phone_id:
                return False
            after = self._clock()
            return (type(after) is datetime and after.tzinfo is not None
                    and before <= after <= before+timedelta(seconds=12))
        except Exception:
            return False
