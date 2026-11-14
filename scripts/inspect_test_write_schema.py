"""Read-only inventory for the next WRITE test phase. No provider calls or grants."""
import json
import os
import inspect_test_read_schema as read

read.TABLES.update({
    'write_policy_present':'nexus_google_write_policy_v1.policies',
    'write_intents_present':'nexus_google_write_oauth_v1.intents',
    'write_credential_locks_present':'nexus_google_write_oauth_v1.credential_locks',
    'write_credentials_present':'nexus_google_write_oauth_v1.credentials',
})


def main():
    try:
        if os.environ.get('RENDER_SERVICE_ID') != read.SERVICE:
            raise ValueError()
        import psycopg
        dsn = os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        def connect():
            return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',
                connect_timeout=5,autocommit=False,
                options='-c default_transaction_read_only=on -c statement_timeout=5000')
        result = read.inspect(connect)
        if result['outcome'] == 'SCHEMA_METADATA_VERIFIED':
            with connect() as con:
                with con.cursor() as cur:
                    cur.execute('SET TRANSACTION READ ONLY')
                    cur.execute("SET LOCAL statement_timeout='5s'")
                    cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',"
                                "current_user='nexus_inbox_teste'")
                    if cur.fetchone() != (True,True):
                        raise ValueError()
                    for key,table in (
                        ('write_policy_empty',read.TABLES['write_policy_present']),
                        ('write_intents_empty',read.TABLES['write_intents_present']),
                        ('write_credential_locks_empty',read.TABLES['write_credential_locks_present']),
                        ('write_credentials_empty',read.TABLES['write_credentials_present'])):
                        if result[key.replace('_empty','_present')]:
                            cur.execute('SELECT count(*)=0 FROM '+table)
                            result[key] = cur.fetchone() == (True,)
                    con.rollback()
        result['write_performed'] = False
    except Exception:
        result = {'outcome':'NOT_VERIFIED','database_written':False,'write_performed':False}
    print('WRITE_PREPARATION_METADATA '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['outcome'] == 'SCHEMA_METADATA_VERIFIED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
