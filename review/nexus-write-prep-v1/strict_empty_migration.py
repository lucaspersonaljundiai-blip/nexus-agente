"""REVIEW ONLY. Caller supplies explicit test-DB connection; never opens a connection.
Empty-target deployment only. Rejects *any* prior target object, even compatible.
No credentials/approval/policy rows/ACLs/activation. One transaction; no IF NOT EXISTS.
"""
from pathlib import Path
import re
import hashlib

FILES = (
 '01_enrollment_schema_REVIEW_ONLY.sql','03_family_base_REVIEW_ONLY.sql',
 'family_confirmation_provenance_v1.sql','family_calendar_audit_outcomes_v1.sql',
 'family_calendar_availability_v1.sql','family_calendar_write_v1.sql',
 'google_approved_service_config_v1.sql','operator_pilot_scope_v1.sql',
 'trinity_test_booking_claim.sql','trinity_test_booking_claim_confirmed_v2.sql',
 'trinity_test_booking_claim_origin_release_v1.sql','pilot_shared_create_occupancy_v3.sql',
 'morpheus_changes_base_extracted.sql','morpheus_changes_occupancy_v2.sql')
SOURCE_HASHES = {'01_enrollment_schema_REVIEW_ONLY.sql': '4af93ef464d77fcba602d59cf3f0d5bd71685af38f1d3f4be027cddd12bd7c3b', '03_family_base_REVIEW_ONLY.sql': 'aac1daa4d5b3cdf913cb136043842df4c6acd803a47ae3d9b45f6b238d2f2dcd', 'family_confirmation_provenance_v1.sql': '8d35ce4d64e85083d834a770e0740400a9669a3cc39953f0c25630034e21a6ec', 'family_calendar_audit_outcomes_v1.sql': 'e7fc61ca78abe25bb26682bdb39e892da9f03bfc49a552d6e5401bdb3cca0290', 'family_calendar_availability_v1.sql': '37bd6644c1020494d4013f8b5a8a47f6cc2891e04c3a11c4611bf571e1eeaa3d', 'family_calendar_write_v1.sql': '4af1609e8c01fc61fdb8b8346afbff4f7751e5ebe2c9dd27105ebfda68aba4dc', 'google_approved_service_config_v1.sql': '67210e26ee4e76b9cd19926a07de9e157571924bc547b4954d46fc1accd68727', 'operator_pilot_scope_v1.sql': '728afd0030fafa1f28cc366ea8f6f9a259566d84de7095f12672e488e7581b76', 'trinity_test_booking_claim.sql': '030e8bc35053d97b30bb1867ead7a4dfeebc842d93df0866ff009b864a72d7c5', 'trinity_test_booking_claim_confirmed_v2.sql': '43fdec296995716541554b81babe85d1ed17d1e9253ea9b26a19da7ad66d5e85', 'trinity_test_booking_claim_origin_release_v1.sql': '6d99efb373c6536cb9b4f9e891821a09153cc0a2dd9331166975e758a6023310', 'pilot_shared_create_occupancy_v3.sql': '67608e6a772dd4dbf84c6308f109e9ba232f7fbbd3b7324c7f26621cbfcbd039', 'morpheus_changes_base_extracted.sql': '46122500b5587996bdb42649139aca6ecf9a75c143d00fbb34ad10dbdbd09a99', 'morpheus_changes_occupancy_v2.sql': '352cb85f72b789bf5026ad5356e73b446b3a217bcdd88ead7f6efaac665c70ef', '04_morpheus_v3_shapes_REVIEW_ONLY.sql': 'a5c7ad216ac542ff512fc207d4758a6dfbc04c4dc484db16c131ef1705969fd6'}
IDENT=r'[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?'

class UnsafeMigration(RuntimeError): pass

def prepare(directory, *, include_reviewed_morpheus_v3=False):
    files=FILES+ (('04_morpheus_v3_shapes_REVIEW_ONLY.sql',) if include_reviewed_morpheus_v3 is True else ())
    if type(include_reviewed_morpheus_v3) is not bool:raise UnsafeMigration('Explicit v3 selection required')
    texts=[]
    for name in files:
        raw=(Path(directory)/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=SOURCE_HASHES[name]:raise UnsafeMigration('Unreviewed source checksum')
        texts.append(raw.decode('utf-8'))
    schemas=set();relations=set();functions=set();body=[]
    for filename,raw in zip(files,texts):
        # Reviewed files use line-level transaction controls and no dynamic SQL.
        sql='\n'.join(l for l in raw.splitlines() if not l.lstrip().startswith('--'))
        if re.search(r'\b(?:GRANT|REVOKE|INSERT|DELETE|TRUNCATE)\b',sql,re.I):
            # DELETE/INSERT in CREATE TRIGGER declarations and trigger logic are expected,
            # so only reject actual top-level statement beginnings below.
            if re.search(r'^\s*(?:GRANT|REVOKE|INSERT|DELETE|TRUNCATE)\b',sql,re.I|re.M):
                raise UnsafeMigration('Non-schema statement in source')
        if filename=='03_family_base_REVIEW_ONLY.sql':
            # Fresh CREATE already defines these fields. Only these two reviewed
            # legacy upgrade statements may be removed for strict empty install.
            for table,column,typ in [('nexus_family_pilot_sessions','offer_snapshot','TEXT'),('nexus_family_pilot_events','reply_payload','JSONB')]:
                pattern=r'ALTER TABLE '+table+r'\s+ADD COLUMN IF NOT EXISTS '+column+' '+typ+r';'
                sql,count=re.subn(pattern,'',sql)
                if count!=1:raise UnsafeMigration('Legacy upgrade source changed')
        schemas.update(re.findall(r'CREATE\s+SCHEMA\s+('+IDENT+')',sql,re.I))
        relations.update(re.findall(r'CREATE\s+(?:TABLE|SEQUENCE)\s+(?:IF\s+NOT\s+EXISTS\s+)?('+IDENT+')',sql,re.I))
        functions.update(re.findall(r'CREATE\s+FUNCTION\s+('+IDENT+')',sql,re.I))
        sql=re.sub(r'^\s*(?:BEGIN|COMMIT);\s*$', '',sql,flags=re.I|re.M)
        if filename=='04_morpheus_v3_shapes_REVIEW_ONLY.sql':
            if include_reviewed_morpheus_v3 is not True:raise UnsafeMigration('Explicit v3 authorization required')
            sql,count=re.subn(r'^\s*ROLLBACK;\s*$','',sql,flags=re.I|re.M)
            if count!=1:raise UnsafeMigration('Review rollback source changed')
        if re.search(r'^\s*(?:BEGIN|COMMIT|ROLLBACK)\b',sql,re.I|re.M):
            # PL/pgSQL BEGIN lines without semicolons are not transaction controls.
            if re.search(r'^\s*(?:COMMIT|ROLLBACK)\b|^\s*BEGIN\s*;',sql,re.I|re.M):raise UnsafeMigration('Nested transaction control')
        sql=re.sub(r'CREATE TABLE IF NOT EXISTS', 'CREATE TABLE',sql,flags=re.I)
        # pg_catalog first protects builtins; explicit public destination avoids
        # unqualified CREATE selecting pg_catalog for a privileged migrator.
        sql=re.sub(r'(CREATE\s+(?:TABLE|SEQUENCE|FUNCTION)\s+)('+IDENT+r')',
            lambda m:m[1]+(m[2] if '.' in m[2] else 'public.'+m[2]),sql,flags=re.I)
        if re.search(r'IF\s+NOT\s+EXISTS',sql,re.I): raise UnsafeMigration('Unsafe conditional DDL')
        body.append(sql)
    def qualify(name):return name.split('.',1) if '.' in name else ('public',name)
    return schemas,{tuple(qualify(n)) for n in relations},{tuple(qualify(n)) for n in functions},body

def install_empty(conn,directory,*,expected_database,expected_owner,expected_server_address,expected_server_port,include_reviewed_morpheus_v3=False):
    """Run only on explicitly approved empty-target DB; failure rolls back all DDL.
    Role must be controlled migration owner. No runtime/autocommit transaction reuse.
    A pre-existing schema/object causes rejection, not migration or repair.
    """
    if conn.autocommit is not True or not expected_database or not expected_owner or not expected_server_address or type(expected_server_port) is not int:
        raise UnsafeMigration('Dedicated explicit database/autocommit connection required')
    schemas,relations,functions,body=prepare(directory,include_reviewed_morpheus_v3=include_reviewed_morpheus_v3)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute('SET LOCAL search_path=pg_catalog,public')
            cur.execute("SET LOCAL lock_timeout='2s'")
            cur.execute("SET LOCAL statement_timeout='20s'")
            cur.execute('SELECT host(inet_server_addr()),inet_server_port()')
            if cur.fetchone()!=(expected_server_address,expected_server_port):raise UnsafeMigration('Wrong database server')
            cur.execute('SELECT current_database(),pg_my_temp_schema()')
            db,temp=cur.fetchone()
            if db!=expected_database or temp!=0:raise UnsafeMigration('Wrong database or temporary namespace')
            cur.execute("SELECT current_user,session_user,current_setting('server_version_num')::int,pg_get_userbyid(datdba) FROM pg_database WHERE datname=current_database()")
            owner,session,version,dbowner=cur.fetchone()
            if owner!=expected_owner or session!=expected_owner or dbowner!=expected_owner or not 180000<=version<190000:
                raise UnsafeMigration('Unreviewed server or migration owner')
            cur.execute("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='public'")
            public_owner=cur.fetchone()
            if public_owner not in ((expected_owner,),('pg_database_owner',)):raise UnsafeMigration('Untrusted public schema owner')
            cur.execute("SELECT 1 FROM pg_namespace n, LATERAL aclexplode(COALESCE(n.nspacl,acldefault('n',n.nspowner))) a WHERE n.nspname='public' AND a.grantee=0 AND a.privilege_type='CREATE'")
            if cur.fetchone():raise UnsafeMigration('PUBLIC can create objects')
            cur.execute("SELECT rolname FROM pg_roles WHERE NOT rolsuper AND rolname NOT IN (%s,'pg_database_owner') AND has_schema_privilege(oid,'public','CREATE')",(expected_owner,))
            if cur.fetchone():raise UnsafeMigration('Unreviewed role can create in public')
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended('nexus-empty-write-schema-1ec1bebc',0))")
            # Full target absence is stricter than accepting guessed compatible shapes.
            for schema in sorted(schemas):
                cur.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s',(schema,))
                if cur.fetchone():raise UnsafeMigration('Target schema already exists; explicit shape review required')
            for schema,name in sorted(relations):
                cur.execute('SELECT c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s',(schema,name))
                if cur.fetchone():raise UnsafeMigration('Target relation already exists; explicit shape review required')
            for schema,name in sorted(functions):
                cur.execute('SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=%s AND p.proname=%s',(schema,name))
                if cur.fetchone():raise UnsafeMigration('Target function already exists; explicit shape review required')
            for sql in body:cur.execute(sql)
            # Verify every declared relation materialized in the trusted exact schema.
            for schema,name in sorted(relations):
                cur.execute('SELECT c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s',(schema,name))
                if not cur.fetchone():raise UnsafeMigration('Missing target after DDL')
    return {'schemas':len(schemas),'relations':len(relations),'functions':len(functions),'committed':True}
