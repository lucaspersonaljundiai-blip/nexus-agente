"""Manually supervised phases; NOT the automatic DrainGuard contract.

Control-plane checks and exclusion of concurrent administrators belong to the
parent's authenticated supervision between EVERY phase. stdin is a command
channel, not evidence. No receipts/files/bools claim remote authentication.
State remains in this process; interruption requires private reconciliation.
"""
from datetime import timedelta
import common
import read_adapter
import renew_read_once
import renew_write_once
from policy_adapter import PolicyAdapter
from supervised_local import LocalChecks
from transaction_guard import require_transactional


class SupervisedAdapter(PolicyAdapter):
    def _validate_guard(self,guard):
        if type(guard) is not LocalChecks:raise TypeError('Concrete local observations required')
    def _drained(self,fence):
        # Overrides the legacy helper NAME, not the automatic guard contract.
        # Only local observations; the parent supplies real external supervision.
        if fence is not self.guard:raise PermissionError('Foreign supervision context')
        if self.guard.check() is not None:raise PermissionError('Invalid local observations')


def journals_empty(conn,clinic):
    """Strict first-pilot precondition: ANY existing row blocks this tool.

Do not infer that terminal-looking states are reconciled. If rows exist, the
parent must stop and perform a separate specific review; no bypass parameter.
"""
    require_transactional(conn,idle=True)
    try:
        with conn.cursor() as cur:
            for table in ('public.trinity_test_booking_claim','public.nexus_family_calendar_writes',
                          'public.nexus_family_pilot_events','public.nexus_meta_test_reply_attempts'):
                cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE clinic_id=%s)',(clinic,))
                common.require(cur.fetchone()==(True,))
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.operations WHERE clinic=%s)',(clinic,))
            common.require(cur.fetchone()==(True,))
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.bookings WHERE clinic=%s AND pending IS NOT NULL)',(clinic,))
            common.require(cur.fetchone()==(True,))
            for table in ('nexus_oauth_v1.enrollment_locks','nexus_google_write_oauth_v1.credential_locks'):
                cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+')')
                common.require(cur.fetchone()==(True,))
    finally:conn.rollback()


class SupervisedPhases:
    def __init__(self,adapter,conn,env):
        if type(adapter) is not SupervisedAdapter:raise TypeError('Supervised adapter required')
        require_transactional(conn,idle=True)
        self.a,self.conn,self.env=adapter,conn,env
        self.original=None;self.disabled=None;self.state='new';self.failed=False
        self.completed=set();self.attempted=set()

    def capture(self):
        require_transactional(self.conn,idle=True)
        self.a._drained(self.a.guard)
        journals_empty(self.conn,self.a.fields['clinic_id'])
        try:return self.a.capture(self.conn,self.a.guard)
        finally:self.conn.rollback()

    def stable(self,current,expected):
        common.require(current.policy==expected.policy and current.decoded_policy==expected.decoded_policy
            and current.scope_row==expected.scope_row and current.config_row==expected.config_row
            and current.custody==expected.custody and current.read.identity==expected.read.identity
            and current.write.identity==expected.write.identity)

    def fresh(self,snapshot):
        require_transactional(self.conn,idle=True)
        try:
            with self.conn.cursor() as cur:
                cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        finally:self.conn.rollback()
        return min(snapshot.read.expires_at,snapshot.write.expires_at)>now+timedelta(minutes=2)

    def phase(self,name):
        common.require(not self.failed)
        try:return self._phase(name)
        except BaseException:
            self.failed=True
            raise

    def _phase(self,name):
        require_transactional(self.conn,idle=True)
        common.require(self.env.get('NEXUS_GOOGLE_CLIENT_ID')==self.a.client_id)
        current=self.capture()
        if name=='inspect':
            common.require(self.state=='new')
            self.original=current;self.state='inspected'
            return 'INSPECTED_SELECT_ONLY'
        if name=='disable-create':
            common.require(self.state=='inspected' and self.original.policy.create_authorized is True)
            self.stable(current,self.original)
            self.disabled=self.a.cas(self.conn,self.a.guard,self.original,enable=False)
            self.stable(self.capture(),self.disabled)
            self.state='disabled';return 'DISABLED_COMMITTED_AND_READ_BACK'
        common.require(self.state=='disabled' and self.disabled is not None)
        self.stable(current,self.disabled)
        if name in ('renew-read','renew-write'):
            kind=name[6:];common.require(kind not in self.attempted)
            self.attempted.add(kind)
            # A non-expired credential may need no exchange. Never loosen the
            # supplied WRITE strictly-expired check; insufficient margin blocks.
            require_transactional(self.conn,idle=True)
            try:
                with self.conn.cursor() as cur:
                    cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            finally:self.conn.rollback()
            credential=getattr(current,kind)
            if credential.expires_at>now+timedelta(minutes=2):
                self.completed.add(kind);return 'CURRENT_'+kind.upper()+'_NO_EXCHANGE'
            if kind=='write':common.require(now>=credential.expires_at)
            self.a._drained(self.a.guard)
            transport=renew_write_once.OnceTransport()
            def provider(old):
                require_transactional(self.conn)
                self.a._drained(self.a.guard)
                updated=(read_adapter.exchange if kind=='read' else renew_write_once.exchange)(old,self.env,transport)
                self.a._drained(self.a.guard)
                return updated
            a=self.a
            if kind=='read':
                status=renew_read_once.run(self.conn,a.user,a.deps,a.payload,a.store,provider)
            else:
                status=renew_write_once.run(self.conn,a.user,a.deps,a.fields,a.vault,a.store,provider,a.client_id)
            if status!='COMMITTED_EXACT_'+kind.upper()+'_RENEWAL':
                self.failed=True;return status
            self.stable(self.capture(),self.disabled)
            self.completed.add(kind);return status
        if name=='readback':
            common.require(self.completed=={'read','write'} and self.fresh(current))
            self.state='reconciled';return 'RECONCILED_FRESH_READ_WRITE'
        raise PermissionError('Phase order rejected')

    def restore(self):
        common.require(not self.failed)
        try:
            common.require(self.state=='reconciled' and self.completed=={'read','write'})
            current=self.capture();self.stable(current,self.disabled)
            common.require(self.fresh(current))
            result=self.a.cas(self.conn,self.a.guard,self.disabled,enable=True)
            self.stable(self.capture(),result)
            self.state='restored'
            return 'CREATE_RESTORED_COMMITTED_AND_READ_BACK_SERVICE_STAYS_BLOCKED'
        except BaseException:
            self.failed=True
            raise
