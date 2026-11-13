import unittest
from unittest.mock import patch
import approved_admin_enrollment_wrapper as w
class Tests(unittest.TestCase):
 def test_pending_rejects_without_prompt_or_connection(self):
  with patch.object(w.getpass,'getpass',side_effect=AssertionError('must not prompt')) as p:
   with self.assertRaises(PermissionError):w.main()
   p.assert_not_called()
 def test_approval_cannot_be_loaded_from_environment(self):
  with patch.dict('os.environ',{'APPROVAL_REFERENCE':'yes','VALID_UNTIL_ISO':'2099-01-01T00:00:00+00:00'}):
   with self.assertRaises(PermissionError):w.sealed_approval()
 def test_existing_provider_rejects_other_key_id(self):
  with self.assertRaises(PermissionError):w.ExistingHostKey(b'x'*32).get('wrong')
if __name__=='__main__':unittest.main()
