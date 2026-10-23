# Operator HTTP smoke — credentials forbidden, integration OFF

This is liveness plumbing, not login, Google consent or Calendar readiness.
Built locally from reviewed WSGI correction `c0a4ddd72cfd0a10a6e0c33049633a7908793e3c`.
The existing JSON response helper is reused. No new framework, storage or provider
layer is introduced. No code initializes the operator runtime or accesses a DB.

## One proposed Gunicorn command

Run from repository root, only after separate target/deployment approval and with
the existing project Gunicorn dependency installed by the approved build:

```sh
gunicorn --chdir nexus_integrado nexus_adaptacao.google_operator_smoke_wsgi:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 30 --access-logfile /dev/null --error-logfile - --limit-request-line 2048 --limit-request-field_size 4096
```

Environment names only:
- `PORT`: platform bind port, consumed by the command.
- `RENDER_GIT_COMMIT`: platform-supplied non-secret full lowercase commit SHA.
- `NEXUS_OPERATOR_SMOKE_MODE`: must remain `off` (default). Any other value makes
  health return503; no value can enable OAuth through this entrypoint.

No client secret, access/refresh token, session key, database DSN, bootstrap record
or Google credential belongs in this smoke environment. No credential loader is
implemented. Do not put query strings/cookies into logs or screenshots.

## Acceptance

- `GET /healthz`:200, service identity, expected remote commit, all integration
  flags false. Missing/invalid commit yields `unavailable`, **not proof of the
  intended version**; deployment acceptance then remains incomplete.
- `HEAD /healthz`: same status, empty body.
- Login/start/callback routes:503 for every method. Names are smoke routing only,
  not an approved Google redirect configuration.
- Other paths:404; other health methods:405.
- Responses are no-store/no-referrer, do not reflect path/query/cookie values, and
  do not retry WSGI output after transport failure.

## Local evidence and limits

Ten focused tests pass, including an actual ephemeral loopback TCP HTTP server
using Python stdlib WSGI and an HTTP client: health200, login/callback503, other404.
The HTTP logger is suppressed. No external request, credential or database used.
Gunicorn is not installed in this executor and was not installed for this task:
the command above is prepared, **not execution-proven**. Neither Render proxy nor
deployment is proved by loopback HTTP. No deployment or paid run was requested.

Reproduce from `nexus_integrado` with the existing test environment:
`PYTHONPATH=.:tests python -m unittest test_google_operator_smoke_wsgi -v`

## Next gates, deliberately outside this patch

1. Confirm approved Render target and billing state; preserve WhatsApp webhook.
   Reusing demo service replaces that demo and requires explicit approval.
2. Publish complete-tree patch and deploy only when authorized. Confirm the
   platform SHA and smoke route results; distinguish liveness from readiness.
3. Trusted HTTPS/proxy mapping and log policy. No blanket trust of forwarded
   headers is introduced by this smoke app.
4. Minimal approved environment loader for the actual runtime, persistent schema,
   restricted DB role, encryption/index keys and supervised bootstrap.
5. Google Web client, exact HTTPS redirect, certificate refresh/cache and separate
   real consent authorization. Calendar remains a separate integration gate.

## Publication evidence and manual laboratory selection

Remote base: PR66 `23a8f27d067aa0a471f584a4e7c1197f41afaba5`.
The dedicated operator runner now selects all 329 offline cases, including its
own 8 guards, runtime, response-boundary regression and TCP loopback smoke.
It still requires exactly 12 PostgreSQL cases with zero skips in an explicitly
authorized future manual run. No new CI run has been authorized or executed.
The earlier 12 real PostgreSQL passes belong only to the remote base SHA, not
to this update. Existing workflow triggers, shared runner, infrastructure and
Render configuration are unchanged. Gunicorn is documented but unavailable in
the local executor; local HTTP evidence uses standard-library wsgiref.
