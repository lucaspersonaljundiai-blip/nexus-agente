# READ consent diagnostic

Based on LIVE commit 04ca55fb70aaca1ed1efd79351b93473aa75a63a. This branch is not a deployment and does not establish the live root cause.

The UI previously discarded the failing phase and status. It now displays fixed SESSION/START and HTTP/network/invalid-response markers only. It never displays exception text, response bodies, CSRF values, OAuth URLs or identities. No scope/authentication changes. The failed action remains disabled; no automatic retry.

Offline fixtures demonstrate: status200 can coexist with READ session401 when the identity allowlist differs; a failed intent write can leave a preflight write completed; locks/CSRF/origin failures fail closed without a new intent. No SQL/provider/API calls were used.

Validation: 7 Python and 10 JavaScript scenarios passed locally. CI not claimed.

From nexus_integrado:
```
python -m unittest discover -s tests -p test_read_diagnostics.py -v
python -c "from nexus_adaptacao.google_read_consent_ui import SCRIPT;open('/tmp/read-script.js','w').write(SCRIPT)"
node tests/read_ui_js.cjs /tmp/read-script.js
```

Before any live retry, reconcile the existing attempt using retained response metadata or bounded, authorized private database checks. Do not infer successful Calendar connectivity from the status endpoint or stored-consent acknowledgement. Do not merge/deploy this diagnostic branch without reviewing the deployment scope.
