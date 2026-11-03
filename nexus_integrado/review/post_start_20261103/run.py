import sys,socket,unittest
from pathlib import Path
from unittest.mock import patch
base=Path(__file__).resolve().parent;root=base.parents[1]
sys.path[:0]=[str(base/'tests'),str(base/'tools'),str(root),str(root/'tests')]
def deny(*a,**k):raise RuntimeError('NETWORK_DISABLED')
names=['test_consent_priority.Tests','test_combined_expiry','test_single_flight_fix','test_diagnostic','test_operator_supervisor_control','test_family_supervised_host.Tests.test_lifecycle_wsgi_runs_once_after_iteration','test_family_supervised_host.Tests.test_worker_exit_and_full_queue_fail_closed','test_family_supervised_host.Tests.test_shutdown_during_inflight_write_prevents_meta','test_family_supervised_host.Tests.test_task_exception_does_not_stop_consumer_or_claim_success']
with patch('socket.socket',side_effect=deny),patch('socket.create_connection',side_effect=deny):
 result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
sys.exit(not result.wasSuccessful())
