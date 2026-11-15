"""Default-off durable admission fence shared by every credential consumer.

No DDL, grants, provider calls or implicit provisioning. group_id MUST be the
existing HMAC READ credential binding (clinic/calendar/account), not an arbitrary
run-only key; this fences all configured lanes using that source. Deployment
must prove every consumer uses this gate and no old process bypasses it.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta
import secrets
from threading import local

class FenceUnavailable(PermissionError):pass

def _aware(value):
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None

class PostgresPilotRefreshFence:
    def __init__(self,*,connect,group_id,clinic_id,run_id,principal,mode='runtime',enabled=False):
        if (enabled is not True or not callable(connect) or type(group_id) is not bytes or len(group_id)!=32
                or mode not in ('runtime','maintenance')
                or any(type(x) is not str or not x or len(x)>256 for x in (clinic_id,run_id,principal))):
            raise ValueError('Explicit private fenced custody required')
        self._connect,self.group_id,self.clinic_id,self.run_id,self._principal,self._mode=(connect,group_id,clinic_id,run_id,principal,mode)
        self._local=local()
    def __repr__(self):return 'PostgresPilotRefreshFence(<protected>)'
    @contextmanager
    def _tx(self):
        con=cur=None
        try:
            con=self._connect()
            if getattr(con,'autocommit',None) is not False:raise ValueError()
            cur=con.cursor()
            cur.execute("SET LOCAL lock_timeout='2s'")
            cur.execute("SET LOCAL statement_timeout='5s'")
            cur.execute('SELECT current_user,session_user')
            if cur.fetchone()!=(self._principal,self._principal):raise ValueError()
            cur.execute('SHOW transaction_isolation')
            if cur.fetchone()!=('read committed',):raise ValueError()
            yield cur
            con.commit()
        except Exception:
            if con is not None:
                try:con.rollback()
                except Exception:pass
            raise FenceUnavailable('Fence unavailable; reconcile uncertain transactions') from None
        finally:
            for value in (cur,con):
                if value is not None:
                    try:value.close()
                    except Exception:pass
    def _row(self,cur):
        cur.execute('SELECT f.generation,f.state,f.owner_nonce,f.maintenance_until,f.authority_until,'
            'w.opens_at,w.closes_at,f.read_refresh_authorized,f.write_refresh_authorized,f.refresh_ready_until,f.custodian_nonce FROM nexus_pilot_refresh_v1.fences f '
            'JOIN nexus_family_pilot_window w ON w.clinic_id=f.clinic_id AND w.active_run_id=f.run_id '
            'WHERE f.group_id=%s AND f.clinic_id=%s AND f.run_id=%s FOR UPDATE OF f',
            (self.group_id,self.clinic_id,self.run_id))
        row=cur.fetchone();cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if (row is None or len(row)!=11 or type(row[0]) is not int or row[0]<1
                or row[1] not in ('RUNNING','DRAINING','DRAINED','REFRESHING','UNKNOWN','CLOSED')
                or not all(_aware(t) for t in (now,row[4],row[5],row[6]))
                or row[7] is not True or row[8] is not True
                or row[4]>row[6] or now>=min(row[4],row[6])):raise ValueError()
        return row,now
    def _fresh(self,cur,minimum,deadline):
        cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
        if not _aware(now) or not minimum<=now<deadline:raise ValueError()
        return now
    def _count(self,cur):
        cur.execute('SELECT COUNT(*) FROM nexus_pilot_refresh_v1.operations WHERE group_id=%s',(self.group_id,))
        return cur.fetchone()[0]
    def _private(self):
        if self._mode!='maintenance':raise FenceUnavailable('Private maintenance custody required')
    @staticmethod
    def _owner(owner):
        if type(owner) is not str or len(owner)!=64 or any(c not in '0123456789abcdef' for c in owner):raise ValueError()
    def snapshot(self):
        with self._tx() as cur:
            row,now=self._row(cur)
            pending=row[1] in ('DRAINING','DRAINED','REFRESHING')
            if pending and (not _aware(row[3]) or now>=row[3]):raise ValueError()
            return dict(group_id=self.group_id,run_id=self.run_id,generation=row[0],state=row[1],owner_nonce=row[2],maintenance_until=row[3],until=row[3],inflight=self._count(cur),
                        authority_until=row[4],opens_at=row[5],closes_at=row[6],database_now=now,
                        read_refresh_authorized=row[7],write_refresh_authorized=row[8],refresh_ready_until=row[9],custodian_nonce=row[10])
    def has_current_operation(self):
        return getattr(self._local,'token',None) is not None
    def current_generation(self):
        token=getattr(self._local,'token',None)
        if token is None:raise FenceUnavailable('Current admission required')
        return token[1]
    @contextmanager
    def operation(self,*,kind,expected_generation=None):
        if kind not in ('request','worker'):raise FenceUnavailable('Unknown operation lane')
        # Owner chosen BEFORE transaction, including ambiguous INSERT commit.
        operation_id=secrets.token_hex(32);generation=None
        if getattr(self._local,'token',None) is not None:raise FenceUnavailable('Nested admission forbidden')
        try:
            with self._tx() as cur:
                row,now=self._row(cur);generation=row[0]
                if row[1]!='RUNNING' or not _aware(row[9]) or now>=row[9] or (expected_generation is not None and
                    (type(expected_generation) is not int or generation!=expected_generation)):raise ValueError()
                cur.execute('INSERT INTO nexus_pilot_refresh_v1.operations '
                    '(group_id,operation_id,generation,kind,started_at) VALUES(%s,%s,%s,%s,%s)',
                    (self.group_id,operation_id,generation,kind,now))
                self._fresh(cur,now,min(row[4],row[6]))
            self._local.token=(operation_id,generation)
            yield generation
        except BaseException:
            # No lease TTL/reaping. Unknown or crashed operation remains durable
            # and prevents private drain. Never call task/provider again here.
            raise
        else:
            with self._tx() as cur:
                cur.execute('DELETE FROM nexus_pilot_refresh_v1.operations '
                    'WHERE group_id=%s AND operation_id=%s AND generation=%s RETURNING operation_id',
                    (self.group_id,operation_id,generation))
                if cur.fetchone()!=(operation_id,):raise ValueError()
        finally:
            self._local.token=None
    def pause(self,owner_nonce):
        self._private();self._owner(owner_nonce)
        with self._tx() as cur:
            row,now=self._row(cur)
            if row[1]!='RUNNING':raise ValueError()
            deadline=min(now+timedelta(seconds=60),row[4],row[6])
            cur.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='DRAINING',owner_nonce=%s,maintenance_until=%s "
                "WHERE group_id=%s AND generation=%s AND state='RUNNING'",
                (owner_nonce,deadline,self.group_id,row[0]))
            if cur.rowcount!=1:raise ValueError()
            self._fresh(cur,now,deadline)
        return self.snapshot()
    def _owned(self,cur,owner,generation,state):
        row,now=self._row(cur)
        if (row[1]!=state or row[2]!=owner or (generation is not None and row[0]!=generation)
                or not _aware(row[3]) or not now<row[3]):raise ValueError()
        return row,now
    def acknowledge_drained(self,owner_nonce):
        self._private();self._owner(owner_nonce)
        with self._tx() as cur:
            row,now=self._owned(cur,owner_nonce,None,'DRAINING')
            if self._count(cur)!=0:raise ValueError()
            cur.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='DRAINED' WHERE group_id=%s AND owner_nonce=%s AND state='DRAINING'",(self.group_id,owner_nonce))
            if cur.rowcount!=1:raise ValueError()
            self._fresh(cur,now,row[3])
        return self.snapshot()
    def claim_refresh(self,owner_nonce,expected_generation):
        self._private();self._owner(owner_nonce)
        with self._tx() as cur:
            row,now=self._owned(cur,owner_nonce,expected_generation,'DRAINED')
            if self._count(cur)!=0:raise ValueError()
            cur.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='REFRESHING' WHERE group_id=%s AND owner_nonce=%s AND state='DRAINED'",(self.group_id,owner_nonce))
            if cur.rowcount!=1:raise ValueError()
            self._fresh(cur,now,row[3])
        return self.snapshot()
    def resume(self,owner_nonce,expected_generation,verify_current):
        self._private();self._owner(owner_nonce)
        if not callable(verify_current):raise FenceUnavailable('Current private verification required')
        with self._tx() as cur:
            row,now=self._owned(cur,owner_nonce,expected_generation,'REFRESHING')
            if self._count(cur)!=0 or verify_current(cur) is not True:raise ValueError()
            self._fresh(cur,now,min(row[3],row[4],row[6]))
            cur.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='RUNNING',generation=generation+1,owner_nonce=NULL,maintenance_until=NULL,refresh_ready_until=NULL "
                "WHERE group_id=%s AND owner_nonce=%s AND generation=%s AND state='REFRESHING'",
                (self.group_id,owner_nonce,expected_generation))
            if cur.rowcount!=1:raise ValueError()
            self._fresh(cur,now,min(row[3],row[4],row[6]))
        return expected_generation+1
    def mark_unknown(self,owner_nonce):
        self._private();self._owner(owner_nonce)
        with self._tx() as cur:
            # No clock-dependent release: even expired maintenance stays fenced.
            cur.execute("UPDATE nexus_pilot_refresh_v1.fences SET state='UNKNOWN' WHERE group_id=%s AND owner_nonce=%s AND state IN ('DRAINING','DRAINED','REFRESHING')",(self.group_id,owner_nonce))
            if cur.rowcount!=1:raise ValueError()

    def attest_ready(self,custodian_nonce,verify_current,*,before_lock=None):
        """Private main-process heartbeat, never an approval issuer or auto-unpause.

        Caller must prove current exact approvals and provider-independent custody.
        No remote request is allowed in verify_current(cursor). First custodian
        owner is pinned by CAS; another process/owner cannot silently take over.
        """
        self._private();self._owner(custodian_nonce)
        if not callable(verify_current) or (before_lock is not None and not callable(before_lock)):
            raise FenceUnavailable('Private readiness verification required')
        with self._tx() as cur:
            # Trusted private caller can take its common scheduling lock first.
            # No runtime request can supply or invoke this callback.
            if before_lock is not None:before_lock(cur)
            row,now=self._row(cur)
            if row[1]!='RUNNING' or row[10] not in (None,custodian_nonce) or verify_current(cur) is not True:raise ValueError()
            deadline=min(now+timedelta(seconds=30),row[4],row[6])
            cur.execute('UPDATE nexus_pilot_refresh_v1.fences SET refresh_ready_until=%s,custodian_nonce=%s '
                'WHERE group_id=%s AND state=%s AND (custodian_nonce IS NULL OR custodian_nonce=%s)',
                (deadline,custodian_nonce,self.group_id,'RUNNING',custodian_nonce))
            if cur.rowcount!=1:raise ValueError()
            self._fresh(cur,now,deadline)
        return deadline
