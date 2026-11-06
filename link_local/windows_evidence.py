"""Evaluate sanitized Windows observations. Test fixtures are NOT PC evidence.

The collector runs on the owner's Windows PC; this module never connects to it.
A passing snapshot is diagnostic evidence, not cryptographic agent attestation.
"""
import argparse
import json
import ntpath
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _path(value):
    return ntpath.normcase(ntpath.normpath(value)) if isinstance(value, str) and value else None


def evaluate(snapshot, *, now=None):
    """Return independent pass/fail/pending gates; never infer real chat identity."""
    now = now or datetime.now(timezone.utc)
    gates = {}
    def gate(name, status, detail):
        gates[name] = {'status': status, 'detail': detail}
    if not isinstance(snapshot, dict):
        snapshot = {}
    collected = _date(snapshot.get('collected_at_utc'))
    source_ok = (type(snapshot.get('schema_version')) is int and snapshot.get('schema_version') == 1
                 and snapshot.get('platform') == 'Windows'
                 and snapshot.get('source') == 'link_windows_collector'
                 and collected is not None
                 and -timedelta(seconds=60) <= now - collected <= timedelta(minutes=10))
    gate('observation', 'pass' if source_ok else 'fail',
         'Recent Windows collector output.' if source_ok else 'Missing, stale or non-Windows observation.')
    root = snapshot.get('install_root')
    sid = snapshot.get('current_user_sid')
    root_ok = isinstance(root, str) and ntpath.isabs(root) and bool(ntpath.splitdrive(root)[0])
    sid_ok = isinstance(sid, str) and sid.startswith('S-1-5-')
    python = ntpath.join(root, '.venv', 'Scripts', 'python.exe') if root_ok else None
    tasks = snapshot.get('tasks')
    tasks = tasks if isinstance(tasks, dict) else {}
    owned = {}
    for role, module in [('server', 'link_local.server'), ('health', 'link_local.heartbeat')]:
        task = tasks.get(role)
        task = task if isinstance(task, dict) else {}
        action = task.get('action')
        action = action if isinstance(action, dict) else {}
        principal = task.get('principal')
        principal = principal if isinstance(principal, dict) else {}
        owned[role] = (root_ok and sid_ok and task.get('exists') is True
                       and type(task.get('action_count')) is int and task.get('action_count') == 1
                       and _path(action.get('execute')) == _path(python)
                       and action.get('arguments') == '-E -s -m link_local.installed_runtime ' + role
                       and _path(action.get('working_directory')) == _path(root)
                       and principal.get('sid') == sid
                       and principal.get('logon_type') == 'InteractiveToken'
                       and principal.get('run_level') == 'LeastPrivilege')
        gate(role + '_task_identity', 'pass' if owned[role] else 'fail',
             'Expected executable, directory, arguments and limited current-user identity.'
             if owned[role] else 'Task absent or does not match this installation.')
    server = tasks.get('server') if isinstance(tasks.get('server'), dict) else {}
    health = tasks.get('health') if isinstance(tasks.get('health'), dict) else {}
    listeners = snapshot.get('listeners')
    listeners = listeners if isinstance(listeners, list) else []
    local_listener = (len(listeners) == 1 and isinstance(listeners[0], dict)
                      and listeners[0].get('address') == '127.0.0.1'
                      and listeners[0].get('port') == 8765
                      and _path(listeners[0].get('executable')) == _path(python))
    live = snapshot.get('live_probe')
    live = live if isinstance(live, dict) else {}
    live_ok = (source_ok and owned['server'] and server.get('state') == 'Running'
               and server.get('enabled') is True and local_listener
               and live.get('status') == 'broker_reachable')
    gate('local_broker', 'pass' if live_ok else 'fail',
         'Expected local process and authenticated ping observed.' if live_ok
         else 'Process, loopback listener or authenticated ping not confirmed.')
    triggers = server.get('triggers')
    triggers = triggers if isinstance(triggers, list) else []
    startup = (owned['server'] and server.get('enabled') is True
               and any(isinstance(t, dict) and t.get('kind') == 'LogonTrigger'
                       and t.get('enabled') is True and t.get('user_sid') == sid for t in triggers))
    gate('logon_configuration', 'pass' if startup else 'fail',
         'Current-user logon trigger configured.' if startup else 'Expected logon trigger missing.')
    triggers = health.get('triggers')
    triggers = triggers if isinstance(triggers, list) else []
    hourly = (source_ok and owned['health'] and health.get('enabled') is True
              and health.get('state') in ('Ready', 'Running')
              and any(isinstance(t, dict) and t.get('enabled') is True
                      and t.get('kind') == 'TimeTrigger' and t.get('interval') == 'PT1H'
                      for t in triggers))
    gate('hourly_configuration', 'pass' if hourly else 'fail',
         'Enabled hourly repetition configured.' if hourly else 'Hourly repetition not confirmed.')
    installed = _date(snapshot.get('installed_at_utc'))
    boot = _date(snapshot.get('boot_at_utc'))
    server_run = _date(server.get('last_run_at_utc'))
    health_run = _date(health.get('last_run_at_utc'))
    time_order_ok = installed is not None and installed <= now + timedelta(seconds=60)
    ran_health = (hourly and time_order_ok and health_run is not None
                  and installed <= health_run <= now + timedelta(seconds=60)
                  and type(health.get('last_result')) is int and health.get('last_result') == 0)
    gate('scheduled_health_execution', 'pass' if ran_health else 'pending',
         'Scheduler reports a successful health run after installation; not a multi-hour history.'
         if ran_health else 'A manual ping does not prove hourly scheduled execution.')
    restarted = (live_ok and startup and time_order_ok and boot is not None
                 and server_run is not None and installed < boot <= server_run <= now + timedelta(seconds=60))
    gate('reboot_recovery', 'pass' if restarted else 'pending',
         'Windows boot after installation and subsequent running task observed; trigger cause not attested.'
         if restarted else 'Windows reboot after installation has not been observed.')
    gate('real_agents', 'pending', 'Local names, credentials and fixtures do not attest real ChatGPT executors.')
    operational = all(gates[k]['status'] == 'pass' for k in gates if k != 'real_agents')
    return {'schema_version': 1, 'transport_operational_evidence': operational,
            'mission_complete': False, 'gates': gates}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        if args.snapshot.stat().st_size > 1024 * 1024:
            raise ValueError('Snapshot too large')
        report = evaluate(json.loads(args.snapshot.read_text(encoding='utf-8-sig')))
    except (OSError, ValueError, TypeError):
        print('Invalid or unreadable LINK evidence snapshot', file=sys.stderr)
        return 2
    text = json.dumps(report, ensure_ascii=True, indent=2)
    if args.output:
        args.output.write_text(text + '\n', encoding='utf-8')
    print(text)
    if any(v['status'] == 'fail' for v in report['gates'].values()):
        return 2
    return 0 if report['transport_operational_evidence'] else 3


if __name__ == '__main__':
    raise SystemExit(main())
