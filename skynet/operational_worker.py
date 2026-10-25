"""Bounded synthetic worker. No arbitrary handler, shell, model or provider."""
import hashlib
import os
import time

from analyst.command_contract import AnalystCommand, validate_command
from analyst.task_interface import AnalystTask, load_profile
from link.worker_contract import ContractError

ANALYST = 'analyst-operational'
WORKER = 'skynet-local-worker'
FIXTURE = b'{"synthetic":true,"observed":3,"expected":3}'


def policy_task(message_id):
    # Local host policy: only this namespace/activity/version, never supplied task scope.
    return AnalystTask('synthetic:' + message_id, 'review_evidence', '1.0.0')


def validate(command):
    return validate_command(command, profile=load_profile(), verified_sender_id=ANALYST,
        authorized_recipient_id=WORKER, authorized_task=policy_task(command.message_id),
        authorization_valid_from=1, authorization_valid_until=2**63-1, now=int(time.time()))


def _run(channel):
    from analyst.operational.runtime import receive, send, decode
    command = decode(receive(channel))
    validate(command)  # recheck current time inside receiving process
    send(channel, dict(message_id=command.message_id, correlation_id=command.correlation_id,
        executor_id=WORKER, worker_pid=os.getpid(), reviewed=True,
        fixture_digest=hashlib.sha256(FIXTURE).hexdigest(), code='completed'))
    channel.close()


def run(channel):
    from analyst.operational.runtime import send
    try:
        _run(channel)
    except (ContractError, EOFError, OSError):
        try:
            send(channel, {'status': 'worker_rejected'})
        except (EOFError, OSError):
            pass
    finally:
        channel.close()
