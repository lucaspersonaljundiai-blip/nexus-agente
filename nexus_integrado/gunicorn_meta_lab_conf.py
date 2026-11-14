"""Privacy-safe Gunicorn access logging for NEXUS Meta LAB only.

Explicit deployment requirement (not enabled by merely committing this file):
  gunicorn --config nexus_integrado/gunicorn_meta_lab_conf.py \
      --chdir nexus_integrado \
      nexus_adaptacao.meta_webhook_wsgi:application \
      --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 30

Never log request lines (%(r)s) or query strings (%(q)s): Meta sends
hub.verify_token in the URL during webhook challenge verification.
Do not print raw HTTP body, signature, cookies, Authorization or Referer.
Check upstream proxy/access logs separately; this only controls Gunicorn.
"""

accesslog = "-"
access_log_format = '%(m)s %(U)s %(s)s'


def post_worker_init(worker):
    # Only an explicitly assembled application starts a consumer. Legacy WSGI
    # stays default-off. Gunicorn calls this after fork and application init.
    from nexus_adaptacao.family_supervised_host import SupervisedHost
    from nexus_adaptacao.operator_supervisor_control import OperatorSupervisorControl
    from nexus_adaptacao.operator_supervisor_wsgi import OperatorSupervisorApplication
    from nexus_adaptacao.current_test_supervisor_wsgi import CurrentTestSupervisor
    app=getattr(worker,'wsgi',None)
    if type(app) is SupervisedHost:app.start()
    elif type(app) in (OperatorSupervisorControl, OperatorSupervisorApplication, CurrentTestSupervisor):app.initialize_worker(worker)


def worker_exit(server,worker):
    from nexus_adaptacao.family_supervised_host import SupervisedHost
    from nexus_adaptacao.operator_supervisor_control import OperatorSupervisorControl
    from nexus_adaptacao.operator_supervisor_wsgi import OperatorSupervisorApplication
    from nexus_adaptacao.current_test_supervisor_wsgi import CurrentTestSupervisor
    app=getattr(worker,'wsgi',None)
    if type(app) is SupervisedHost:
        if app.stop() is not True:
            worker.log.warning('NEXUS_FAMILY_SHUTDOWN result=reconciliation_required')
    elif type(app) in (OperatorSupervisorControl, OperatorSupervisorApplication, CurrentTestSupervisor):
        app.close()
