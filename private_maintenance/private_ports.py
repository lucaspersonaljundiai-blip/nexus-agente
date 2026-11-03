"""Connect the offline core to supplied private renewers and CAS adapter.

No CLI/connect/env discovery; no production DrainGuard implementation. Caller
must supply an opaque fence issued by real verified pause/drain infrastructure.
The core never fabricates this fence, never resumes, and never removes locks.
"""
import read_adapter
import renew_write_once as write_renewal
from maintenance import Credential
from policy_adapter import PolicyAdapter
from transaction_guard import require_transactional


class PrivateMaintenancePorts:
    def __init__(self,*,adapter,connection,fence,env,early_refresh=None):
        require_transactional(connection,idle=True)
        if type(adapter) is not PolicyAdapter:raise TypeError('Concrete private CAS adapter required')
        if type(fence) is bool or fence is None:raise TypeError('Real drain fence required')
        if env.get('NEXUS_GOOGLE_CLIENT_ID')!=adapter.client_id:
            raise PermissionError('OAuth client binding changed')
        self.adapter,self.conn,self.fence,self.env=adapter,connection,fence,env
        self.early_refresh=early_refresh
        self.snapshots={}
        self.used=False
        self.failure_reason=""
    def close(self):
        # Resource cleanup only; never clear durable locks or restore policy here.
        self.conn.close()
    def pause_and_drain(self):
        # A real pause/drain MUST already have produced this fence externally.
        # This name satisfies the core interface; it does not claim to stop a
        # worker here. Do not call without the separately verified real guard.
        if self.used:raise PermissionError('Maintenance attempt already used')
        self.used=True
        self.assert_quiescent(self.fence)
        return self.fence
    def assert_quiescent(self,fence):
        require_transactional(self.conn)
        if fence is not self.fence:raise PermissionError('Foreign fence')
        try:self.adapter._drained(fence)
        except Exception as exc:
            from safe_diagnostics import reason
            self.failure_reason=reason(exc)
            raise
    def now(self):
        require_transactional(self.conn,idle=True)
        self.assert_quiescent(self.fence)
        try:
            with self.conn.cursor() as cur:
                cur.execute('SELECT clock_timestamp()');return cur.fetchone()[0]
        finally:self.conn.rollback()
    def _snapshot(self):
        require_transactional(self.conn,idle=True)
        try:return self.adapter.capture(self.conn,self.fence)
        finally:self.conn.rollback()
    def inspect_policy(self,fence):
        self.assert_quiescent(fence)
        snapshot=self._snapshot()
        # Never replace the evidence for a revision: same revision with changed
        # ciphertext/identity/config must not become a new accepted baseline.
        key=snapshot.policy.revision
        if key in self.snapshots:
            old=self.snapshots[key]
            if (old.policy!=snapshot.policy or old.scope_row!=snapshot.scope_row
                    or old.config_row!=snapshot.config_row or old.custody!=snapshot.custody
                    or old.read.identity!=snapshot.read.identity or old.write.identity!=snapshot.write.identity):
                raise PermissionError('Maintenance snapshot changed')
        else:self.snapshots[key]=snapshot
        return snapshot.policy
    def inspect_credentials(self,fence):
        self.assert_quiescent(fence)
        s=self._snapshot()
        return {'read':s.read,'write':s.write}
    def cas_create(self,fence,expected,enable):
        self.assert_quiescent(fence)
        snapshot=self.snapshots[expected.revision]
        if snapshot.policy!=expected:raise PermissionError('Foreign policy')
        result=self.adapter.cas(self.conn,fence,snapshot,enable=enable)
        self.snapshots[result.policy.revision]=result
        # Independently read committed state before the coordinator advances.
        if self.inspect_policy(fence)!=result.policy:raise PermissionError('CAS readback changed')
        return result.policy
    def renew_once(self,fence,kind):
        require_transactional(self.conn,idle=True)
        self.assert_quiescent(fence)
        if self.env.get('NEXUS_GOOGLE_CLIENT_ID')!=self.adapter.client_id:
            raise PermissionError('OAuth client binding changed')
        if kind not in ('read','write'):raise PermissionError('Unknown profile')
        current=self.inspect_policy(fence)
        if current.create_authorized is not False:raise PermissionError('CREATE still enabled')
        a=self.adapter
        def guarded(provider):
            def call(old):
                self.assert_quiescent(fence)
                # No new cursor/transaction here: existing run holds current
                # principal/policy/credential locks and repeats its own checks.
                updated=provider(old)
                self.assert_quiescent(fence)
                return updated
            return call
        if kind=='read':
            import renew_read_once
            transport=write_renewal.OnceTransport()
            return renew_read_once.run(self.conn,a.user,a.deps,a.payload,a.store,
                guarded(lambda old:read_adapter.exchange(old,self.env,transport)),early_refresh=self.early_refresh,profile=getattr(a,'profile',None))
        transport=write_renewal.OnceTransport()
        return write_renewal.run(self.conn,a.user,a.deps,a.fields,a.vault,a.store,
            guarded(lambda old:write_renewal.exchange(old,self.env,transport)),a.client_id,early_refresh=self.early_refresh,profile=getattr(a,'profile',None),changes_enabled=getattr(a,'changes_enabled',False))
