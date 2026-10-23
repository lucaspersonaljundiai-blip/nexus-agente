"""Opt-in integration check using only session-local TEMP tables and fake HTTP.

Runs during single-worker initialization, before serving requests. No persisted
clinic rows, real identities, Google requests or WhatsApp sends are used. Closing
the exclusive connection removes all fixtures even after failure.
"""
import hashlib
import hmac
import json
from unittest.mock import patch


def run(dsn):
    import psycopg
    from . import family_pilot_pg as pilot
    from . import family_pilot_receipts as ledger
    from . import family_pilot_send_once as sender
    from . import family_pilot_window as window
    from .integration_envelope import inspect_signed_webhook
    key=b'synthetic-runtime-smoke-key-1234567890'
    clinic='runtime-synthetic-fixture';phone='1368227223044885';patient='0000000000001'
    event='a'*64;provider='wamid.RUNTIME_PG_SYNTHETIC'
    digest=pilot._digest(key,'family_contact',clinic,patient)
    db=psycopg.connect(dsn,connect_timeout=5,
        options='-c statement_timeout=5000 -c lock_timeout=2000')
    try:
        if db.execute('SELECT current_database()').fetchone()[0] != 'nexus_whatsapp_test_inbox':
            raise RuntimeError('Test database required')
        statements=[pilot._SESSION_SQL,pilot._BOOKING_SQL,pilot._EVENTS_SQL,
            pilot._META_STATUS_SQL,window._WINDOW_DDL,window._AUDIT_DDL,*ledger._SCHEMA]
        db.execute('CREATE TEMP TABLE nexus_family_pilot_contacts '
            '(clinic_id TEXT,contact_digest TEXT,role TEXT,consent_confirmed BOOLEAN)')
        # Pin CREATE and lookup to the temporary namespace. The application
        # uses unqualified CREATE TABLE IF NOT EXISTS; without this, CREATE
        # would target public even while SELECT sees a same-named TEMP table.
        db.execute('SET search_path TO pg_temp')
        for sql in statements:
            db.execute(sql.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS',1))
        db.execute('INSERT INTO nexus_family_pilot_contacts VALUES (%s,%s,%s,TRUE)',(clinic,digest,'PAI'))
        db.execute('INSERT INTO nexus_family_pilot_events '
            '(clinic_id,event_digest,sender_digest,reply_text,delivery_state) '
            'VALUES (%s,%s,%s,%s,%s)',(clinic,event,digest,'SIMULACAO sintetica','queued'))
        db.commit()
        class Connection:
            def __enter__(self):return self
            def cursor(self):return db.cursor()
            def __exit__(self,kind,value,tb):
                db.rollback() if kind else db.commit()
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,limit):return json.dumps({'messages':[{'id':provider}]}).encode()
        class Opener:
            calls=0
            def open(self,*args,**kwargs):self.calls+=1;return Response()
        opener=Opener()
        env={'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
            'NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
            'NEXUS_META_TEST_PHONE_NUMBER_ID':phone,'NEXUS_META_EVENT_DIGEST_KEY':key.decode(),
            'NEXUS_META_ACCESS_TOKEN':'synthetic-only-'+'x'*40,
            'NEXUS_META_GRAPH_VERSION':'v24.0','NEXUS_META_POSTGRES_DSN':'postgresql://unused.invalid/fixture'}
        def raw(state):
            return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[
                {'field':'messages','value':{'messaging_product':'whatsapp',
                 'metadata':{'phone_number_id':phone},'statuses':[
                  {'id':provider,'recipient_id':patient,'status':state}]}}]}]}).encode()
        def receive(state):
            body=raw(state);secret=b'synthetic-app-secret-123456789012345678'
            sig='sha256='+hmac.new(secret,body,hashlib.sha256).hexdigest()
            inspected=inspect_signed_webhook(body,sig,app_secret=secret,clinic_phone_ids={clinic:phone})
            return pilot.ingest_pilot_message(body,clinic_id=inspected['clinic_id'],
                digest_key=key,test_phone_number_id=phone,dsn='postgresql://unused.invalid/fixture')
        with patch('psycopg.connect',return_value=Connection()), patch.object(
                sender.urllib.request,'build_opener',return_value=opener):
            first=receive('delivered')
            if first['receipt']['correlated']:raise RuntimeError('Premature correlation')
            sent=sender.send_prepared_reply_once(env,clinic_id=clinic,sender=patient,event_digest=event)
            if not sent['receipt_link_persisted'] or not sent['delivery_confirmed']:
                raise RuntimeError('Sender integration failed')
            duplicate=receive('delivered')
            if duplicate['new'] or not duplicate['receipt']['delivery_confirmed']:
                raise RuntimeError('Deduplication failed')
            try:
                sender.send_prepared_reply_once(env,clinic_id=clinic,sender=patient,event_digest=event)
            except PermissionError:pass
            else:raise RuntimeError('Duplicate send allowed')
            if opener.calls != 1:raise RuntimeError('Duplicate external attempt')
        with db.cursor() as cur:
            ledger.record_verified_receipt(cur,provider_state='failed',clinic_id=clinic,
                phone_id=phone,sender_digest=digest,provider_id=provider,digest_key=key)
        db.rollback()
        result=ledger.inspect_reply_receipts(db.cursor(),clinic_id=clinic,event_digest=event)
        if not result['delivery_confirmed'] or result['failure_observed']:
            raise RuntimeError('Rollback failed')
        # Catalog proof that every fixture table is temporary in this connection.
        names=['nexus_family_pilot_contacts','nexus_family_reply_refs',
               'nexus_family_reply_receipts','nexus_family_pilot_events']
        for name in names:
            if db.execute('SELECT relpersistence FROM pg_class WHERE oid=to_regclass(%s)',(name,)).fetchone()[0]!='t':
                raise RuntimeError('Fixture isolation failed')
        db.rollback()
        return {'passed':True,'receipt_before_response':True,'sender_bound':True,
            'duplicate_blocked':True,'rollback_verified':True,'temporary_tables_only':True,
            'external_sends':0}
    finally:
        db.close()
