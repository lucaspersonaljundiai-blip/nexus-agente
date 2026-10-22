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
