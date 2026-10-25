"""Local disposable PG smoke suite. No remote DB, provider or COMMIT.

Minimal temporary CREATE fixture, real original ChangeStore DDL. Not a full
production migration, durability or concurrent-writer proof. Requires psycopg3.
"""
import ast
import json
import os
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[2]


def settings(env):
    if env.get('NEXUS_LAB_PG_ACK')!='disposable-local-rollback-only':raise ValueError()
    host=env.get('NEXUS_LAB_PG_HOST');name=env.get('NEXUS_LAB_PG_DATABASE','')
    user=env.get('NEXUS_LAB_PG_USER','');port=env.get('NEXUS_LAB_PG_PORT','')
    if host!='127.0.0.1' or not re.fullmatch(r'nexus_lab_[a-z0-9_]{1,40}',name):raise ValueError()
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,62}',user):raise ValueError()
    if not re.fullmatch(r'[0-9]{1,5}',port) or not 1<=int(port)<=65535:raise ValueError()
    return dict(host=host,hostaddr=host,dbname=name,user=user,port=int(port),
        password=env.get('NEXUS_LAB_PG_PASSWORD',''),connect_timeout=5,sslmode='disable',
        options='-c statement_timeout=5000 -c lock_timeout=2000')


def ddl(text):
    for node in ast.parse(text).body:
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='SCHEMA_SQL' for t in node.targets):
            value=ast.literal_eval(node.value)
            if type(value) is str:return value
    raise ValueError('Original DDL missing')


def migration(text):
    lines=[s for s in text.splitlines() if s.strip() and not s.lstrip().startswith('--')]
    if not lines or lines[0].strip()!='BEGIN;' or lines[-1].strip()!='COMMIT;':raise ValueError()
    body='\n'.join(lines[1:-1])
    if re.search(r'\b(BEGIN|COMMIT|ROLLBACK|SAVEPOINT|END)\b',body,re.I):raise ValueError()
    return body


def insert(c,table,row):
    c.execute('INSERT INTO '+table+' ('+','.join(row)+') VALUES ('+
              ','.join('%s' for _ in row)+')',tuple(row.values()))


def run(db):
    sys.path[:0]=[str(ROOT/'nexus_integrado'),str(ROOT/'nexus_integrado/tests'),str(ROOT/'fixture')]
    import test_morpheus_change_finalize_v2 as f
    import morpheus_change_claim_v2 as claim
    import morpheus_change_finalize_v2 as finish
    from dataclasses import replace
    from datetime import datetime
    if db.autocommit is not False:raise ValueError()
    c=db.cursor()
    try:
        c.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        c.execute("SELECT to_regnamespace('morpheus_changes_v1'),to_regclass('trinity_test_booking_claim')")
        if c.fetchone()!=(None,None):raise ValueError('Existing objects refused')
        c.execute(ddl((ROOT/'tools/morpheus_lab/fixtures/morpheus_booking_changes_source.py').read_text()))
        c.execute(migration((ROOT/'nexus_integrado/sql/morpheus_changes_occupancy_v2.sql').read_text()))
        seed=f.FinalizeTests();seed.setUp()
        try:state=seed.c;kw=dict(seed.kw)
        finally:seed.doCleanups()
        types={str:'TEXT',int:'BIGINT',datetime:'TIMESTAMPTZ'}
        cols={k:types.get(type(v),'TEXT') for k,v in state.origin.items()}
        cols.update(clinic_id='TEXT',booking_id='TEXT',updated_at='TIMESTAMPTZ')
        c.execute('CREATE TEMP TABLE trinity_test_booking_claim ('+
                  ','.join(k+' '+v for k,v in cols.items())+') ON COMMIT DROP')
        passed=[]
        for case in ('reschedule','cancel','overlap','origin_failure'):
            c.execute('SAVEPOINT scenario')
            try:
                insert(c,'morpheus_changes_v1.bookings',dict(state.booking,clinic='clinic',booking='booking',pending=None))
                insert(c,'trinity_test_booking_claim',dict(state.origin,clinic_id='clinic',booking_id='booking'))
                final=dict(kw)
                if case=='cancel':final.update(evidence=replace(kw['evidence'],operation='cancel',target=None),resulting_etag=None)
                args={k:v for k,v in final.items() if k!='resulting_etag'}
                if case=='overlap':args['evidence']=replace(args['evidence'],target=args['evidence'].source)
                if case=='overlap':
                    try:claim.stage_first_change_claim_in_transaction(c,**args)
                    except claim.ChangeClaimRejected:pass
                    else:raise AssertionError('Overlap accepted')
                    c.execute('SELECT count(*) FROM morpheus_changes_v1.operations');assert c.fetchone()==(0,)
                else:
                    claim.stage_first_change_claim_in_transaction(c,**args)
                    if case=='origin_failure':
                        c.execute('UPDATE trinity_test_booking_claim SET execution_fence=999')
                        c.execute('SAVEPOINT finalization')
                        try:finish.stage_first_applied_change_in_transaction(c,**final)
                        except finish.ChangeFinalizationRejected:c.execute('ROLLBACK TO SAVEPOINT finalization')
                        else:raise AssertionError('Wrong fence accepted')
                        c.execute('RELEASE SAVEPOINT finalization')
                        c.execute('SELECT revision,pending FROM morpheus_changes_v1.bookings');assert c.fetchone()==(0,'change-operation')
                        c.execute('SELECT state FROM morpheus_changes_v1.operations');assert c.fetchone()==('claimed',)
                        c.execute('SELECT count(*) FROM morpheus_changes_v1.applied_events');assert c.fetchone()==(0,)
                        c.execute('SELECT occupancy_state FROM trinity_test_booking_claim');assert c.fetchone()==('held',)
                    else:
                        finish.stage_first_applied_change_in_transaction(c,**final)
                        c.execute('SELECT revision,pending,active FROM morpheus_changes_v1.bookings');assert c.fetchone()==(1,None,case!='cancel')
                        c.execute('SELECT count(*) FROM morpheus_changes_v1.applied_events');assert c.fetchone()==(1,)
                        c.execute('SELECT occupancy_state FROM trinity_test_booking_claim');assert c.fetchone()==('cancelled' if case=='cancel' else 'superseded',)
                passed.append(case)
            finally:
                c.execute('ROLLBACK TO SAVEPOINT scenario');c.execute('RELEASE SAVEPOINT scenario')
        return passed
    finally:db.rollback();c.close()


def main():
    try:
        if not __debug__:raise ValueError("Assertions required")
        config=settings(os.environ)
        import psycopg
        db=psycopg.connect(**config,autocommit=False)
        try:
            passed=run(db)
            with db.cursor() as c:
                c.execute("SELECT to_regnamespace('morpheus_changes_v1'),to_regclass('trinity_test_booking_claim')")
                if c.fetchone()!=(None,None):raise AssertionError('Outer rollback failed')
            db.rollback()
        finally:db.close()
        print(json.dumps(dict(passed=passed,outer_rollback_verified=True,provider_calls=0,
                             concurrency_tested=False,durable_commit_tested=False)))
        return 0
    except Exception as error:
        print(json.dumps(dict(passed=False,error_type=type(error).__name__)),file=sys.stderr)
        return 1
if __name__=='__main__':sys.exit(main())
