"""Default-off roster writer; explicit test_participant_admin grant only.

No grant issuance, connection, commit, rollback or network. Protected schema and
least-privilege ACLs are host prerequisites. Grant/revocation writers must take
the same clinic/professional advisory lock before modifying authorization.
"""
import hashlib,json
from datetime import datetime
from test_participant_create_pg import _command,TestParticipantRejected

_TABLE='nexus_test_participant_admin_v1.grants'
_FIELDS=('scope','enabled','participant_ref','clinic_id','sender_ref','channel_id',
    'command_json','selection_event_hash','selection_ref','request_ref','selection_revision',
    'source_patient_ref','config_source_ref','config_revision','config_digest','valid_from',
    'valid_until','offer_expires_at','execution_valid_until','policy_version',
    'buffer_policy_revision','buffer_policy_digest','occupancy_digest')

class TestParticipantAdmin:
    def __init__(self,*,enabled=False):
        if type(enabled) is not bool:raise ValueError('Explicit enable flag required')
        self.enabled=enabled

    def provision(self,cur,*,roster_id,configuration,grant_revision,expected_revision=None):
        """Configuration is proposed data, never authority. Return provisional ID.

        expected_revision=None creates; otherwise exact CAS to next revision.
        A roster cannot change clinic/professional identity. Historical revisions
        are appended alongside its current head in the caller's transaction.
        """
        try:
            if self.enabled is not True:raise ValueError()
            from nexus_adaptacao.google_service_delegation_pg import _principal,_aware,_label
            from nexus_adaptacao.google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL
            if cur.connection.autocommit is not False:raise ValueError()
            cur.execute('SHOW transaction_isolation')
            if cur.fetchone()!=('read committed',):raise ValueError()
            if (not _label(roster_id) or type(configuration) is not dict
                    or set(configuration)!=set(_FIELDS) or type(grant_revision) is not int
                    or grant_revision<1 or (expected_revision is not None and
                        (type(expected_revision) is not int or expected_revision<1))):raise ValueError()
            # Freeze caller input before validating or hashing it.
            r=json.loads(json.dumps(configuration,allow_nan=False))
            if r['scope']!='test_participant_only' or type(r['enabled']) is not bool:raise ValueError()
            c,canonical=_command(r['command_json']);i=c.intent
            if (r['command_json']!=canonical or i.operation!='create'
                    or r['participant_ref']!=c.patient_ref or r['clinic_id']!=i.clinic_id
                    or any(not _label(r[k]) for k in ('participant_ref','clinic_id','sender_ref',
                        'channel_id','selection_ref','request_ref','source_patient_ref',
                        'config_source_ref','policy_version','buffer_policy_revision'))
                    or any(type(r[k]) is not int or r[k]<1 for k in ('selection_revision','config_revision'))
                    or any(type(r[k]) is not str or len(r[k])!=64 or
                        any(ch not in '0123456789abcdef' for ch in r[k]) for k in
                        ('selection_event_hash','config_digest','buffer_policy_digest','occupancy_digest'))):raise ValueError()
            times={k:_aware(datetime.fromisoformat(r[k])) for k in
                ('valid_from','valid_until','offer_expires_at','execution_valid_until')}
            if not times['valid_from']<times['offer_expires_at']<=times['execution_valid_until']<=times['valid_until']:raise ValueError()
            principal=_principal(cur)
            # Runtime provisioning principal can write roster, NEVER grants.
            cur.execute('''SELECT
              pg_catalog.has_table_privilege(%s::oid,'nexus_test_participant_admin_v1.grants','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
              pg_catalog.has_any_column_privilege(%s::oid,'nexus_test_participant_admin_v1.grants','INSERT,UPDATE,REFERENCES'),
              pg_catalog.has_schema_privilege(%s::oid,'nexus_test_participant_admin_v1','CREATE'),
              EXISTS(SELECT 1 FROM pg_catalog.pg_class WHERE oid='nexus_test_participant_admin_v1.grants'::regclass AND relowner=%s::oid),
              EXISTS(SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname='nexus_test_participant_admin_v1' AND nspowner=%s::oid)''',
              (principal['role_oid'],)*5)
            if cur.fetchone()!=(False,)*5:raise ValueError()
            # First lock is the common resource lock; no row lock preceded it.
            cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(i.clinic_id,i.professional_id),))
            binding=(principal['database_oid'],principal['role_oid'],i.clinic_id,
                i.professional_id,r['participant_ref'],r['sender_ref'],r['channel_id'])
            sql='''SELECT grant_ref,revision,scope,valid_from,valid_until,revoked
              FROM nexus_test_participant_admin_v1.grants WHERE database_oid=%s AND role_oid=%s
              AND clinic_id=%s AND professional_id=%s AND participant_ref=%s AND sender_ref=%s AND channel_id=%s'''
            def grant():
                cur.execute(sql,binding);g=cur.fetchone()
                cur.execute('SELECT CLOCK_TIMESTAMP()');now=_aware(cur.fetchone()[0])
                if (not g or len(g)!=6 or not _label(g[0]) or type(g[1]) is not int
                        or g[1]!=grant_revision or g[2]!='test_participant_admin' or g[5] is not False
                        or not _aware(g[3])<=now<_aware(g[4])
                        or not g[3]<=times['valid_from']<times['valid_until']<=g[4]
                        or now>=times['offer_expires_at'] or i.start<=now):raise ValueError()
                return g,now
            g,now=grant()
            cur.execute('SELECT revision,configuration FROM nexus_test_create_roster WHERE roster_id=%s FOR UPDATE',(roster_id,))
            old=cur.fetchone()
            if expected_revision is None:
                if old is not None:raise ValueError()
                revision=1
            else:
                if not old or old[0]!=expected_revision:raise ValueError()
                old_command,_=_command(json.loads(old[1])['command_json'])
                if (old_command.intent.clinic_id,old_command.intent.professional_id)!=(i.clinic_id,i.professional_id):raise ValueError()
                revision=expected_revision+1
            encoded=json.dumps(r,sort_keys=True,separators=(',',':'),allow_nan=False)
            if len(encoded.encode())>32768:raise ValueError()
            if _principal(cur)!=principal or grant()[0]!=g:raise ValueError()
            if expected_revision is None:
                cur.execute('''INSERT INTO nexus_test_create_roster(roster_id,revision,configuration)
                  VALUES(%s,%s,%s) ON CONFLICT DO NOTHING RETURNING revision''',(roster_id,revision,encoded))
            else:
                cur.execute('''UPDATE nexus_test_create_roster SET revision=%s,configuration=%s
                  WHERE roster_id=%s AND revision=%s AND configuration=%s RETURNING revision''',
                  (revision,encoded,roster_id,expected_revision,old[1]))
            if cur.fetchone()!=(revision,):raise ValueError()
            cur.execute('''INSERT INTO nexus_test_participant_admin_v1.roster_revisions
              (roster_id,revision,configuration,configuration_sha256,grant_ref,grant_revision,
               database_oid,role_oid,recorded_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (roster_id,revision,encoded,hashlib.sha256(encoded.encode()).hexdigest(),g[0],g[1],
               principal['database_oid'],principal['role_oid'],now))
            if _principal(cur)!=principal or grant()[0]!=g:raise ValueError()
            return dict(roster_id=roster_id,revision=revision,persisted=False)
        except Exception:raise TestParticipantRejected('Test roster provisioning unavailable; roll back') from None
