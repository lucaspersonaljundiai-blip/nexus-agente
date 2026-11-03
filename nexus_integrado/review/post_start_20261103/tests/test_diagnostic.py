import unittest,sqlite3,json
from diagnostic import inspect_applied_replies
class Cursor:
    def __init__(self,db):self.cur=db.cursor();self.statements=[]
    def execute(self,sql,args):
        if not sql.strip().upper().startswith('SELECT'):raise AssertionError('read-only')
        self.statements.append(sql);return self.cur.execute(sql.replace('%s','?'),args)
    def fetchone(self):return self.cur.fetchone()
class Tests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.addCleanup(self.db.close)
        self.db.executescript('''CREATE TABLE nexus_family_calendar_writes(clinic_id,operation_id,source_event_digest,contact_digest,state);
        CREATE TABLE nexus_family_pilot_events(clinic_id,event_digest,sender_digest,delivery_state);
        CREATE TABLE nexus_family_reply_refs(clinic_id,provider_ref,event_digest);
        CREATE TABLE nexus_family_reply_receipts(clinic_id,provider_ref,provider_state);''')
        self.cur=Cursor(self.db)
    def operation(self,state='applied',reply='queued',clinic='verified',event='synthetic-event',contact='synthetic-person'):
        self.db.execute('INSERT INTO nexus_family_calendar_writes VALUES(?,?,?,?,?)',(clinic,event,event,contact,state))
        if reply is not None:self.db.execute('INSERT INTO nexus_family_pilot_events VALUES(?,?,?,?)',(clinic,event,contact,reply))
    def receipt(self,status,clinic='verified',event='synthetic-event',ref='synthetic-provider'):
        self.db.execute('INSERT INTO nexus_family_reply_refs VALUES(?,?,?)',(clinic,ref,event))
        self.db.execute('INSERT INTO nexus_family_reply_receipts VALUES(?,?,?)',(clinic,ref,status))
    def read(self):return inspect_applied_replies(self.cur,clinic_id='verified')
    def test_applied_queued_signal_no_false_delivery_or_action(self):
        self.operation();r=self.read();self.assertEqual(r['counts']['applied_recorded'],1)
        self.assertEqual(r['counts']['reply_queued'],1);self.assertEqual(r['counts']['delivery_receipt_recorded'],0)
        self.assertFalse(r['retry_authorized']);self.assertFalse(r['create_performed']);self.assertFalse(r['send_performed'])
        self.assertEqual(len(self.cur.statements),1)
        self.assertNotIn('synthetic',json.dumps(r))
    def test_meta_accepted_not_device_delivery(self):
        self.operation(reply='accepted');self.receipt('sent');r=self.read()['counts']
        self.assertEqual(r['meta_accepted_recorded'],1);self.assertEqual(r['delivery_receipt_recorded'],0)
    def test_delivery_requires_correlated_same_tenant_receipt(self):
        self.operation(reply='accepted');self.receipt('delivered',clinic='foreign')
        self.assertEqual(self.read()['counts']['delivery_receipt_recorded'],0)
        self.receipt('delivered');self.assertEqual(self.read()['counts']['delivery_receipt_recorded'],1)
    def test_duplicate_receipts_do_not_inflate_counts(self):
        self.operation(reply='accepted');self.receipt('delivered');self.receipt('read')
        self.assertEqual(self.read()['counts']['delivery_receipt_recorded'],1)
    def test_conflicting_receipts_report_both_not_silent_success(self):
        self.operation(reply='accepted');self.receipt('delivered');self.receipt('failed')
        r=self.read()['counts'];self.assertEqual(r['delivery_receipt_recorded'],1);self.assertEqual(r['failure_receipt_recorded'],1)
    def test_unknown_create_is_not_reported_applied(self):
        self.operation(state='unknown');self.assertEqual(self.read()['counts']['applied_recorded'],0)
    def test_unknown_reply_does_not_authorize_retry(self):
        self.operation(reply='unknown');r=self.read();self.assertEqual(r['counts']['reply_attempt_uncertain'],1);self.assertFalse(r['retry_authorized'])
    def test_missing_and_wrong_contact_record_are_not_assumed_delivered(self):
        self.operation(reply=None);self.db.execute('INSERT INTO nexus_family_pilot_events VALUES(?,?,?,?)',('verified','synthetic-event','foreign-contact','accepted'))
        self.assertEqual(self.read()['counts']['missing_matching_reply'],1)
    def test_receipt_cannot_bypass_mismatched_contact(self):
        self.operation(reply=None)
        self.db.execute('INSERT INTO nexus_family_pilot_events VALUES(?,?,?,?)',('verified','synthetic-event','foreign-contact','accepted'))
        self.receipt('delivered');self.receipt('failed')
        counts=self.read()['counts']
        self.assertEqual(counts['missing_matching_reply'],1)
        self.assertEqual(counts['delivery_receipt_recorded'],0)
        self.assertEqual(counts['failure_receipt_recorded'],0)
    def test_other_tenant_operations_excluded(self):
        self.operation(clinic='foreign');self.assertEqual(self.read()['counts']['applied_recorded'],0)
    def test_select_denial_propagates_not_zero_success(self):
        class Denied:
            def execute(self,*args):raise PermissionError('denied')
        with self.assertRaises(PermissionError):inspect_applied_replies(Denied(),clinic_id='verified')
