"""Fixed WRITE custody profiles. Selecting one creates no schema or authority.

V6 has separate SQL namespaces AND cryptographic domains. A copied legacy
envelope/reference cannot become a V6 credential or enrollment policy.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class _Profile:
    name: str
    oauth_schema: str
    policy_schema: str

    def domain(self, legacy):
        return legacy if self.name == 'legacy-v1' else 'nexus-v6:' + legacy


_LEGACY = _Profile('legacy-v1', 'nexus_google_write_oauth_v1',
                   'nexus_google_write_policy_v1')
_V6 = _Profile('v6-isolated-v1', 'nexus_v6_google_write_oauth_v1',
               'nexus_v6_google_write_policy_v1')


def storage_profile(name):
    # Exact strings only. No identifiers or profile objects from a request.
    if type(name) is str:
        if name == _LEGACY.name:
            return _LEGACY
        if name == _V6.name:
            return _V6
    raise ValueError('Unknown WRITE storage profile')
