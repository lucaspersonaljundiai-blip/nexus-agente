"""Explicit owner-only READY run and temporary CREATE policy. No Calendar POST.

Meta routing and exact Events-list calendar metadata are checked before SQL.
No DDL or runtime ACL expansion. Unknown commit => reconcile; never rerun.
"""
import json
from contextlib import closing
from datetime import datetime,timezone,timedelta
import urllib.request
from urllib.parse import quote,urlencode

from .v6_private_pilot_config import SoloPilotConfig,unique
from .v6_private_credential_preflight import configuration
from .v6_write_enrollment_policy_once import enrollment_payload,FIELDS,REFERENCE
from .v6_private_pilot_runtime import owner_connection,WORKER
from .v6_exclusive_meta_line import V6ExclusiveMetaLine,PHONE
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_integrado.nexus_adaptacao.v6_google_write_connection import connect_v6_write
from nexus_integrado.nexus_adaptacao.operator_whatsapp_send import _NoRedirect


def verify_calendar_metadata(binding,config,credential,*,opener=None):
    url='https://www.googleapis.com/calendar/v3/calendars/'+quote(binding['calendar_id'],safe='')+'/events?'+urlencode({
        'timeMin':config.start.isoformat(),'timeMax':config.end.isoformat(),'maxResults':'1',
        'fields':'summary,timeZone,accessRole'})
    req=urllib.request.Request(url,method='GET',headers={'Authorization':'Bearer '+credential.access_token,'Accept':'application/json'})
    call=opener or urllib.request.build_opener(_NoRedirect()).open
    with call(req,timeout=8) as response:
        raw=response.read(8193)
        if response.status!=200 or len(raw)>8192:raise ValueError()
        data=json.loads(raw,object_pairs_hook=unique)
    if (type(data) is not dict or data.get('summary')!=config.calendar_summary
            or data.get('timeZone')!='America/Sao_Paulo' or data.get('accessRole') not in ('owner','writer')):
        raise PermissionError('Exact test calendar unavailable')
    return True


def provision_once(env,*,clock=lambda:datetime.now(timezone.utc),receipt=None):
    if env.get('NEXUS_V6_PRIVATE_PILOT_APPROVED')!='YES' or env.get('RENDER_SERVICE_ID')!=WORKER:
        return 'V6_PILOT_PROVISION_DISABLED'
    conn=None;committing=False;stage='CONFIG'
    try:
        c=SoloPilotConfig.parse(env['NEXUS_V6_PILOT_CONFIG_JSON'],now=clock())
        b,(key,index)=configuration(env)
        if not c.eligible(b,now=clock()):raise ValueError()
        cipher=EnvelopeCipher(_KeyProvider(key))
        connect=lambda:connect_v6_write(env['NEXUS_V6_PRIVATE_DATABASE_URL'])
        vault=PostgresWriteCredentialVault(connect,cipher,index_key=index,clock=clock,storage_profile='v6-isolated-v1')
        fields={k:b[k] for k in FIELDS[:4]}
        stage='V6_ACCESS'
        credential=vault._load_access_binding(fields,c.closes_at)
        if credential.granted_scopes!=WRITE_SCOPES or c.authority_until+timedelta(minutes=2)>=credential.expires_at:raise ValueError()
        stage='META_LINE'
        line=V6ExclusiveMetaLine(access_token=env['NEXUS_V6_META_ACCESS_TOKEN'],graph_version='v27.0',enabled=True)
        if not line.verify(access_token=env['NEXUS_V6_META_ACCESS_TOKEN'],graph_version='v27.0',phone_number_id=PHONE):raise ValueError()
        stage='CALENDAR_METADATA'
        verify_calendar_metadata(b,c,credential)
        checked=clock();locator,_=enrollment_payload(env)
        conn=owner_connection(env)
        with conn.cursor() as cur:
            cur.execute('LOCK TABLE nexus_v6_google_write_policy_v1.policies,nexus_v6_google_write_oauth_v1.credentials,'
                'nexus_v6_google_write_oauth_v1.credential_locks,nexus_v6_google_write_oauth_v1.intents,'
                'nexus_v6_test.runs,nexus_v6_test.bookings,nexus_v6_test.leases,nexus_v6_test.offers,'
                'nexus_v6_test.outbound_attempts IN SHARE ROW EXCLUSIVE MODE')
            stage='RUN_UNUSED'
            cur.execute("SELECT to_regclass('nexus_v6_test.media_attempts')")
            if cur.fetchone()!=(None,):
                cur.execute('LOCK TABLE nexus_v6_test.media_attempts IN SHARE ROW EXCLUSIVE MODE')
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v6_test.media_attempts WHERE state IN ('ATTEMPTED','UNKNOWN'))")
                if cur.fetchone()!=(False,):raise ValueError()
            cur.execute('SELECT clock_timestamp(),'
                'EXISTS(SELECT 1 FROM nexus_v6_test.runs WHERE fence_state<>\'CLOSED\' OR run_id=%s),'
                'EXISTS(SELECT 1 FROM nexus_v6_test.bookings),EXISTS(SELECT 1 FROM nexus_v6_test.leases WHERE state=\'ACTIVE\'),'
                'EXISTS(SELECT 1 FROM nexus_v6_test.offers WHERE run_id=%s),'
                'EXISTS(SELECT 1 FROM nexus_v6_test.outbound_attempts WHERE state IN (\'ATTEMPTED\',\'UNKNOWN\')),'
                'EXISTS(SELECT 1 FROM nexus_v6_google_write_oauth_v1.credential_locks),'
                'EXISTS(SELECT 1 FROM nexus_v6_google_write_oauth_v1.intents)',(c.run_id,c.run_id))
            # A separately approved NEW run may follow a CLOSED, zero-booking
            # pilot. Preserve its offer/outbox/RELEASED-lease history. Existing
            # run IDs, any booking, ACTIVE I/O or uncertain send still deny.
            row=cur.fetchone();now=row[0]
            if (row[1:]!=(False,)*7 or not checked<=now<checked+timedelta(seconds=10)
                    or not c.opens_at<=now<c.closes_at-timedelta(minutes=5)):raise ValueError()
            stage='POLICY'
            cur.execute('SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,'
                'refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext '
                'FROM nexus_v6_google_write_policy_v1.policies WHERE binding_hash=%s FOR UPDATE',(locator,))
            policy=cur.fetchone()
            if (policy is None or policy[2:10]!=(True,True,False,False,False,False,False,False)
                    or c.authority_until>policy[1]):raise ValueError()
            payload=json.loads(cipher.open('nexus-v6:google-write-policy-v1',locator,policy[10:13]),object_pairs_hook=unique)
            if (any(payload.get(k)!=b[k] for k in FIELDS) or payload.get('credential_ref')!=credential.credential_ref
                    or payload.get('policy_ref')!=REFERENCE or payload.get('consent_ref')!=REFERENCE):raise ValueError()
            # Re-read the access snapshot while the protected tables are locked;
            # only SELECTs occur on the independent restricted connection.
            refreshed=vault._load_access_binding(fields,c.closes_at)
            if refreshed!=credential or refreshed.access_token!=credential.access_token:raise ValueError()
            cur.execute('INSERT INTO nexus_v6_test.runs(run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,'
                'fence_state,relay_enabled,consent_current,calendar_exclusive) '
                "VALUES(%s,%s,%s,%s,%s,%s,'READY',FALSE,TRUE,TRUE)",
                (c.run_id,b['clinic_id'],b['calendar_id'],c.opens_at,c.closes_at,c.authority_until))
            cur.execute('UPDATE nexus_v6_google_write_policy_v1.policies SET create_authorized=TRUE '
                'WHERE binding_hash=%s AND revision=%s RETURNING revision',(locator,policy[0]))
            ack=cur.fetchone()
            if ack is None:raise ValueError()
        committing=True;conn.commit()
        if receipt is not None:receipt['policy_revision']=ack[0]
        return 'V6_PILOT_READY_COMMIT_ACK_NO_START'
    except Exception:
        if conn is not None:
            try:conn.rollback()
            except Exception:pass
        return 'V6_PILOT_PROVISION_UNKNOWN_NO_RETRY' if committing else 'V6_PILOT_PROVISION_DENIED_'+stage+'_NO_START'
    finally:
        if conn is not None:conn.close()
