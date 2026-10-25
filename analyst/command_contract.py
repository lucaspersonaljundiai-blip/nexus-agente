"""Pure proposed Analyst -> executor command boundary for #128.

No authentication, grant, lease, execution, delivery or ACK is performed here.
Host authority MUST come from independently verified policy, never this envelope.
This does not adapt execute_local to Skynet or change WorkerEvent.agent_id (the
executor) or SELF-ACK. LINK still owns transport and durable replay/conflict checks.
"""
from dataclasses import dataclass, fields

from analyst.task_interface import AnalystProfile, AnalystTask
from link.worker_contract import ContractError, _identifier, _integer


def _require_fields(value):
    # Called only after exact DTO type checks. Inspect instance storage so a
    # deleted field with a class-level default cannot silently regain authority.
    if any(field.name not in vars(value) for field in fields(value)):
        raise ContractError("missing_command_field")


def _validate_task(task):
    if type(task) is not AnalystTask:
        raise ContractError("invalid_command_task")
    _require_fields(task)
    for value in (task.task_id, task.activity, task.instruction_version):
        if type(value) is not str:
            raise ContractError("invalid_command_task")
        _identifier(value)


@dataclass(frozen=True)
class AnalystCommand:
    """Untrusted description, not a credential. IDs have separate semantics.

    message_id identifies one immutable command; retain it on retry.
    correlation_id groups related messages and is NOT a deduplication key.
    Validity is a half-open interval of Unix UTC seconds.
    """
    message_id: str
    correlation_id: str
    sender_id: str
    recipient_id: str
    task: AnalystTask
    valid_from: int
    valid_until: int

    def __post_init__(self):
        for value in (self.message_id, self.correlation_id,
                      self.sender_id, self.recipient_id):
            if type(value) is not str:
                raise ContractError("invalid_command_identifier")
            _identifier(value)
        _validate_task(self.task)
        _integer(self.valid_from)
        _integer(self.valid_until)
        if self.valid_from >= self.valid_until:
            raise ContractError("invalid_command_validity")


def validate_command(command: AnalystCommand, *, profile: AnalystProfile,
                     verified_sender_id: str, authorized_recipient_id: str,
                     authorized_task: AnalystTask, authorization_valid_from: int,
                     authorization_valid_until: int, now: int) -> AnalystTask:
    """Validate one snapshot against trusted host inputs; return the existing task.

    Host must authenticate the sender, authorize this exact task/activity/version
    for that sender and recipient, and supply its own clock and policy validity.
    The recipient parameter is trusted routing policy, NOT proof of a second
    authenticated runtime. Neither the profile nor the command supplies authority.
    Recheck at dispatch; success does not guarantee future validity or execution.
    No state is stored: repeated IDs/content conflicts require LINK reconciliation.
    """
    if (type(command) is not AnalystCommand or type(profile) is not AnalystProfile
            or type(authorized_task) is not AnalystTask):
        raise ContractError("invalid_command_context")
    _require_fields(command)
    _require_fields(profile)
    command.__post_init__()
    _validate_task(authorized_task)
    for value in (verified_sender_id, authorized_recipient_id,
                  profile.agent_id, profile.instruction_version):
        if type(value) is not str:
            raise ContractError("invalid_command_context")
        _identifier(value)
    profile.__post_init__()
    for value in (authorization_valid_from, authorization_valid_until, now):
        _integer(value)
    if (command.sender_id != profile.agent_id
            or command.sender_id != verified_sender_id
            or command.recipient_id != authorized_recipient_id
            or command.recipient_id == command.sender_id):
        raise ContractError("command_identity_mismatch")
    if (command.task != authorized_task
            or command.task.activity not in profile.allowed_activities
            or command.task.instruction_version != profile.instruction_version):
        raise ContractError("command_scope_denied")
    if not (authorization_valid_from <= command.valid_from <= now
            < command.valid_until <= authorization_valid_until):
        raise ContractError("command_validity_denied")
    return command.task
