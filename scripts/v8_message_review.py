"""Owner-only durable review; no message payloads copied or provider effects."""
from hashlib import sha256
from .v8_session_store import error_code


class MessageReview:
    def __init__(self,store,scope):
        if set(scope)!={'clinic_id','calendar_id','phone_id'}:
            raise PermissionError('Review scope required')
        self.store=store
        self.scope=tuple(scope[k] for k in ('clinic_id','calendar_id','phone_id'))

    def serialized(self,item):
        # Separate namespace from the coordinator's nested session lock.
        # Same attendance identity before and after promotion.
        return self.store.leader_lock('review-'+sha256(item['id'].encode()).hexdigest())

    def blocked(self,item):
        # Same identity for intake and its promoted session; promotion
        # must not bypass a hold from the prior attendance stage.
        with self.store.owner_transaction() as cur:
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_attendance_review "
                        "WHERE attendance_id=%s AND (clinic_id,calendar_id,phone_id)=(%s,%s,%s))",
                        (item['id'],*self.scope))
            return cur.fetchone()==(True,)

    def record(self,item,error):
        table,field={'INTAKE':('v8_intake_states','intake_id'),
                     'SESSION':('v8_session_sessions','session_id')}[item['kind']]
        with self.store.owner_transaction() as cur:
            cur.execute("INSERT INTO nexus_v7_test.v8_attendance_review "
                        "(attendance_id,kind,clinic_id,calendar_id,phone_id,failure_code) "
                        "SELECT "+field+",%s,clinic_id,calendar_id,binding_json->>'phone_id',%s "
                        "FROM nexus_v7_test."+table+" WHERE "+field+"=%s "
                        "AND (clinic_id,calendar_id,binding_json->>'phone_id')=(%s,%s,%s) "
                        "ON CONFLICT DO NOTHING",
                        (item['kind'],error_code(error),item['id'],*self.scope))
            if cur.rowcount==0:
                cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_v7_test.v8_attendance_review "
                            "WHERE attendance_id=%s AND (clinic_id,calendar_id,phone_id)=(%s,%s,%s))",
                            (item['id'],*self.scope))
                if cur.fetchone()!=(True,):
                    raise PermissionError('Review target outside scope')

    def audit_expired_intakes(self):
        # Include historical receipts arriving after promotion. They remain
        # evidence of the original intake, never become a new patient action.
        with self.store.owner_transaction() as cur:
            cur.execute("INSERT INTO nexus_v7_test.v8_expired_intake_review(intake_id,event_digest,reason) "
                        "SELECT i.intake_id,i.event_digest,CASE WHEN EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_sessions s "
                        "WHERE s.fresh_intake_id=t.intake_id) THEN 'PROMOTED_INTAKE_UNCONSUMED' ELSE 'INTAKE_EXPIRED' END FROM nexus_v7_test.v8_intake_inbox i "
                        "JOIN nexus_v7_test.v8_intake_states t USING(intake_id) "
                        "WHERE (t.clinic_id,t.calendar_id,t.binding_json->>'phone_id')=(%s,%s,%s) "
                        "AND (t.expires_at<=clock_timestamp() OR EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_sessions s "
                        "WHERE s.fresh_intake_id=t.intake_id)) "
                        "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_intake_events e "
                        "WHERE e.intake_id=i.intake_id AND e.inbox_event_digest=i.event_digest) "
                        "AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_expired_intake_review r "
                        "WHERE r.intake_id=i.intake_id AND r.event_digest=i.event_digest) "
                        "ORDER BY i.created_at,i.event_digest LIMIT 200 ON CONFLICT DO NOTHING",self.scope)
            return cur.rowcount
