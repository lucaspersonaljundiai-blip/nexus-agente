"""Explicit test-only transition of existing active READ consent to until-revoked."""
import base64
import json
import os
import sys
from private_apply_test_read_policy import APPROVED_TEST_BINDING, EnvelopeCipher, _digest, _json
import hmac

SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'


def update_policy(connect, cipher, index, *, commit=False):
    con = None
    commit_started = False
    stage = 'target'
    try:
        if type(commit) is not bool or type(index) is not bytes or len(index) != 32:
            raise ValueError()
        binding = APPROVED_TEST_BINDING
        locator = _digest(index,'calendar-read-policy-binding',list(binding))
        subject_hash = hmac.digest(index,_json(['nexus-operator-index-v1','subject',
            ['https://accounts.google.com',binding[3]]]),'sha256')
        con = connect()
        if con.autocommit is not False:
            raise ValueError()
        cur = con.cursor()
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL idle_in_transaction_session_timeout='15s'")
        cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',"
                    "current_user='nexus_inbox_teste',session_user='nexus_inbox_teste'")
        if cur.fetchone() != (True,True,True): raise ValueError()
        stage = 'principal'
        cur.execute('SELECT active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals '
                    'WHERE subject_hash=%s FOR SHARE',(subject_hash,))
        principal = cur.fetchone()
        expected_principal = dict(issuer='https://accounts.google.com',subject=binding[3],
            operator_id=binding[0],clinic_id=binding[1],calendar_id=binding[2],google_link_authorized=True)
        if (principal is None or principal[0] is not True
                or json.loads(cipher.open('operator-principal',subject_hash,principal[1:])) != expected_principal):
            raise ValueError()
        stage = 'policy'
        cur.execute("SELECT revision,read_authorized,clinic_consented,paused,revoked,"
                    "valid_until<=clock_timestamp(),key_id,nonce,ciphertext "
                    "FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s FOR UPDATE",(locator,))
        row = cur.fetchone()
        if row is None or len(row)!=9 or row[1:6]!=(True,True,False,False,True): raise ValueError()
        expected = dict(operator_id=binding[0],clinic_id=binding[1],calendar_id=binding[2],
            google_account=binding[3],professional_id='profissional-piloto',
            unit_id='unidade-piloto',calendar_timezone='America/Sao_Paulo')
        if json.loads(cipher.open('calendar-read-policy',locator,row[6:9])) != expected: raise ValueError()
        stage = 'update'
        cur.execute("UPDATE nexus_calendar_policy_v1.policies SET valid_until='infinity'::timestamptz "
                    "WHERE binding_hash=%s AND revision=%s AND read_authorized IS TRUE "
                    "AND clinic_consented IS TRUE AND paused IS FALSE AND revoked IS FALSE "
                    "AND valid_until<=clock_timestamp() "
                    "RETURNING revision,valid_until='infinity'::timestamptz,"
                    "read_authorized,clinic_consented,paused,revoked",(locator,row[0]))
        changed = cur.fetchone()
        if (changed is None or len(changed)!=6 or type(changed[0]) is not int
                or changed[0]<=row[0] or changed[1:]!=(True,True,True,False,False)): raise ValueError()
        if not commit:
            con.rollback()
            cur.close()
            con.close()
            con = None
            with connect() as check:
                with check.cursor() as verify:
                    verify.execute('SET TRANSACTION READ ONLY')
                    verify.execute("SELECT revision,read_authorized,clinic_consented,paused,revoked,"
                        "valid_until<=clock_timestamp(),key_id,nonce,ciphertext "
                        "FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s",(locator,))
                    if verify.fetchone()!=row: raise ValueError()
                    check.rollback()
            return {'outcome':'POLICY_REHEARSAL_ROLLED_BACK','binding_verified':True,
                    'policy_flags_unchanged':True,'calendar_read_performed':False}
        stage = 'commit'
        commit_started = True
        con.commit()
        cur.close()
        con.close()
        con = None
        stage = 'independent_readback'
        with connect() as check:
            with check.cursor() as verify:
                verify.execute('SET TRANSACTION READ ONLY')
                verify.execute("SET LOCAL statement_timeout='5s'")
                verify.execute("SELECT revision,valid_until='infinity'::timestamptz,"
                    "read_authorized,clinic_consented,paused,revoked FROM "
                    "nexus_calendar_policy_v1.policies WHERE binding_hash=%s",(locator,))
                if verify.fetchone()!=changed: raise ValueError()
                check.rollback()
        return {'outcome':'READ_UNTIL_REVOKED_COMMITTED_AND_READ_BACK','binding_verified':True,
                'policy_flags_unchanged':True,'operator_session_extended':False,
                'google_scopes_changed':False,'calendar_read_performed':False}
    except Exception:
        if con is not None:
            try: con.rollback()
            except Exception: pass
        return {'outcome':'UNKNOWN_RECONCILE_NO_RETRY' if commit_started else 'REJECTED_NO_COMMIT',
                'stage':stage,'calendar_read_performed':False}
    finally:
        if con is not None:
            try: con.close()
            except Exception: pass


def main():
    modes={'--rehearse-approved-test-read-until-revoked':False,
           '--apply-approved-test-read-until-revoked':True}
    if len(sys.argv)!=2 or sys.argv[1] not in modes: return 2
    try:
        if os.environ.get('RENDER_SERVICE_ID')!=SERVICE: raise ValueError()
        import psycopg
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        encryption=base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'),validate=True)
        index=base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'),validate=True)
        if len(encryption)!=32 or len(index)!=32 or encryption==index: raise ValueError()
        class Provider:
            def active(self): return 'render-v1',encryption
            def get(self,key):
                if key!='render-v1': raise ValueError()
                return encryption
        def connect():
            return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',
                connect_timeout=5,autocommit=False)
        result=update_policy(connect,EnvelopeCipher(Provider()),index,commit=modes[sys.argv[1]])
    except Exception:
        result={'outcome':'REJECTED_NO_COMMIT','stage':'inputs','calendar_read_performed':False}
    print('TEST_READ_UNTIL_REVOKED '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['outcome'] in ('POLICY_REHEARSAL_ROLLED_BACK',
        'READ_UNTIL_REVOKED_COMMITTED_AND_READ_BACK') else 1


if __name__=='__main__': raise SystemExit(main())
