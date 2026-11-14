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
from threading import RLock


def build_host_reader(*, oauth, page_loader, enabled=False, read_refresher=None):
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
        page_loader=page_loader, clock=oauth.clock, enabled=True, read_refresher=read_refresher)


class OperatorReadReaderFactory:
    """One refresher per guarded host configuration, only for the READ UI.

    A certificate/backend renewal preserves access memory and uncertainty holds.
    Neither construction nor cache selection calls the database or Google. The
    factory belongs to one immutable host configuration. Configuration guard is
    checked on each factory use and again at the refresh transport boundary.
    """
    def __init__(self, *, page_loader, exchange, guard):
        if not all(callable(x) for x in (page_loader,exchange,guard)):
            raise ValueError('Explicit READ refresh factory dependencies required')
        self._page,self._exchange,self._guard = page_loader,exchange,guard
        self._lock = RLock()
        self._oauth = self._reader = None
        self._refresher = None
        self._vault = self._clock = None

    def __repr__(self): return 'OperatorReadReaderFactory(<protected>)'

    def __call__(self, oauth):
        from .google_read_refresh_memory import MemoryReadRefresher
        from .google_read_refresh_pg import PostgresReadRefreshSource
        self._guard()
        with self._lock:
            if self._refresher is not None and (
                    oauth.vault is not self._vault or oauth.clock is not self._clock):
                raise PermissionError('READ refresh dependencies changed; restart required')
            if oauth is not self._oauth:
                if self._refresher is None:
                    source = PostgresReadRefreshSource(oauth.vault)
                    self._refresher = MemoryReadRefresher(load_source=source,exchange=self._exchange,
                        clock=oauth.clock,enabled=True)
                    self._vault,self._clock = oauth.vault,oauth.clock
                reader = build_host_reader(oauth=oauth,page_loader=self._page,enabled=True,
                    read_refresher=self._refresher)
                self._oauth,self._reader = oauth,reader
            return self._reader

