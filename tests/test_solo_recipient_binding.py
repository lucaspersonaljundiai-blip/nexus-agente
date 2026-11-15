"""No identifiers returned from private recipient assessment."""
import importlib.util,json,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('solo_binding',Path(__file__).resolve().parents[1]/'scripts/inspect_solo_recipient_binding.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


class Binding(unittest.TestCase):
    def test_exact_single_consent_bound_and_redacted(self):
        r=module.assessment([('PAI','a'*64,True)],'a'*64,False)
        self.assertTrue(r['sole_patient_consented']);self.assertTrue(r['sole_patient_matches_requested_recipient'])
        self.assertNotIn('a'*64,json.dumps(r))
    def test_other_digest_unconsented_or_multiple_contacts_refused(self):
        for rows in [[('PAI','b'*64,True)],[('PAI','a'*64,False)],[('PAI','a'*64,True),('MEDICO','b'*64,True)],[]]:
            with self.subTest(rows=rows):self.assertFalse(module.assessment(rows,'a'*64,False)['sole_patient_consented'])
    def test_owner_overlap_remains_visible_instead_of_authorized(self):
        r=module.assessment([('PAI','a'*64,True)],'a'*64,True)
        self.assertTrue(r['operator_number_equals_patient'])
        self.assertNotIn('owner_approved',r)


if __name__=='__main__':unittest.main()
