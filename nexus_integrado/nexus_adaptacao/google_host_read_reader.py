"""Explicit host composition for operator READ; no grants or provisioning.

Disabled unless an independently authorized host injects this factory. The
existing policy repository requires separately provisioned, non-owner SELECT
privileges and current administrator-owned policy; OAuth linkage does not imply
read authorization. Transport is explicit. This module performs no I/O at build.
"""
from .google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_pg_storage import PostgresOAuthStorage
from .google_operator_calendar_reader import GoogleOperatorCalendarReader


def build_host_reader(*, oauth, page_loader, enabled=False):
    if (enabled is not True or not callable(page_loader)
            or oauth.enabled is not True or oauth.identity_profile_enabled is not True
            or type(oauth.resolve_operator) is not GoogleOAuthOperatorSessionResolver
            or type(oauth.vault) is not PostgresOAuthStorage
            or oauth.vault.identity_profile_enabled is not True):
        raise ValueError('Explicit READ host dependencies required')
    vault=oauth.vault
    policy=PostgresCalendarReadPolicyRepository(vault._connect,vault._cipher,
        index_key=vault._index_key,clock=oauth.clock)
    return GoogleOperatorCalendarReader(resolve_operator=oauth.resolve_operator,
        load_read_policy=policy.load_read_policy, load_credential=vault.load_read_credential,
        page_loader=page_loader, clock=oauth.clock, enabled=True)
