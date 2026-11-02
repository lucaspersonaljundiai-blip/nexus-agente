"""LOCAL future config: keep privacy logging, initialize exact wrapper once."""
accesslog='-'
access_log_format='%(m)s %(U)s %(s)s'
workers=1
threads=2
preload_app=False

def post_worker_init(worker):
    from host_observation import HostObservationApplication
    app=getattr(worker,'wsgi',None)
    if type(app) is not HostObservationApplication:raise PermissionError('Exact observation wrapper required')
    app.initialize_worker(worker)

def worker_exit(server,worker):
    from host_observation import HostObservationApplication
    app=getattr(worker,'wsgi',None)
    if type(app) is HostObservationApplication:app.close()
