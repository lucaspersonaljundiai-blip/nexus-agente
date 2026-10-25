"""Independent PR129 tests. Missing-field cases specify desired safe rejection.

Offline only: no authentication, executor, ledger, network, durable ACK or E2E.
Run from repository root with PYTHONPATH=.:tools/morpheus_lab.
"""
from copy import deepcopy
from dataclasses import replace
import unittest
from analyst.command_contract import AnalystCommand, validate_command
from analyst.task_interface import AnalystProfile, AnalystTask
from link.worker_contract import ContractError


class MutationReview(unittest.TestCase):
    def setUp(self):
        self.task=AnalystTask('task-1','review_evidence','1.0.0')
        self.command=AnalystCommand('message-1','correlation-1','analyst-operational','skynet',self.task,1000,1100)
        self.host=dict(profile=AnalystProfile('analyst-operational','1.0.0',('review_evidence',)),
            verified_sender_id='analyst-operational',authorized_recipient_id='skynet',
            authorized_task=deepcopy(self.task),authorization_valid_from=900,
            authorization_valid_until=1200,now=1000)
    def validate(self,command=None,**host):
        return validate_command(self.command if command is None else command,**(self.host|host))
    def test_mutated_envelope_values_rejected_with_safe_codes(self):
        for field,value in (('message_id','secret\nvalue'),('task',{}),('valid_from',True),
                            ('valid_until',999),('recipient_id',None)):
            with self.subTest(field=field):
                cmd=deepcopy(self.command);object.__setattr__(cmd,field,value)
                with self.assertRaises(ContractError) as e:self.validate(cmd)
                self.assertRegex(str(e.exception),r'^[a-z_]+$')
    def test_mutated_profile_activities_and_activation_rejected(self):
        for field,value in (('allowed_activities',[]),('allowed_activities',()),
                            ('allowed_activities',('send_campaign',)),('allowed_activities',(True,)),
                            ('automation_active',True),('instruction_version','2.0.0')):
            with self.subTest(field=field,value=value):
                profile=deepcopy(self.host['profile']);object.__setattr__(profile,field,value)
                with self.assertRaises(ContractError):self.validate(profile=profile)
    def test_mutated_authorized_task_type_fields_rejected(self):
        for field in ('task_id','activity','instruction_version'):
            task=deepcopy(self.task);object.__setattr__(task,field,True)
            with self.subTest(field=field),self.assertRaises(ContractError):self.validate(authorized_task=task)
    def test_valid_task_mutation_does_not_change_independent_host_authority(self):
        cmd=deepcopy(self.command);object.__setattr__(cmd.task,'task_id','different-task')
        with self.assertRaisesRegex(ContractError,'command_scope_denied'):self.validate(cmd)
    def test_revalidation_catches_expiry_and_revoked_host_scope(self):
        self.assertEqual(self.task,self.validate())
        with self.assertRaises(ContractError):self.validate(now=1100)
        with self.assertRaises(ContractError):self.validate(authorized_recipient_id='other')
    def test_command_missing_required_field_should_reject_with_contract_error(self):
        cmd=deepcopy(self.command);object.__delattr__(cmd,'message_id')
        with self.assertRaises(ContractError):self.validate(cmd)
    def test_authority_missing_required_field_should_reject_with_contract_error(self):
        profile=deepcopy(self.host['profile']);object.__delattr__(profile,'allowed_activities')
        with self.assertRaises(ContractError):self.validate(profile=profile)
    def test_input_values_remain_unchanged(self):
        before=deepcopy((self.command,self.host));self.validate();self.assertEqual(before,(self.command,self.host))

if __name__=='__main__':unittest.main()
