import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from register_single_test_contact import stage
from unittest.mock import MagicMock
class SoloContact(unittest.TestCase):
    def test_empty_roster_never_implies_consent_or_persists_phone(self):
        c=MagicMock();c.fetchone.return_value=('read committed',);c.fetchall.return_value=[];c.rowcount=1
        phone='5511999999999';r=stage(c,phone=phone,key=b'k'*32)
        self.assertFalse(r['consent_confirmed']);self.assertNotIn(phone,str(c.execute.call_args_list));self.assertNotIn(phone,str(r))
    def test_existing_other_contact_not_overwritten(self):
        c=MagicMock();c.fetchone.return_value=('read committed',);c.fetchall.return_value=[('PAI','foreign',False)]
        with self.assertRaises(PermissionError):stage(c,phone='5511999999999',key=b'k'*32)
        self.assertFalse(any(call.args[0].startswith(('INSERT ','UPDATE ')) for call in c.execute.call_args_list))
    def test_bad_phone_rejected_before_queries(self):
        c=MagicMock()
        with self.assertRaises(ValueError):stage(c,phone='invalid',key=b'k'*32)
        c.execute.assert_not_called()
if __name__=='__main__':unittest.main()
