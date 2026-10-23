# Local composition: existing published host + deadline + WSGI output boundary

This is a partial, synthetic local checkout, NOT a publishable Git tree.
Local base: 4e9deda4b00e33594281b39184b66c80815cd8da; its reviewed runtime/login
paths correspond to PR66 remote 846b824b4c21ab909b8491c7ef562c3a10893fa6.
Published host base: deployed 0866cc940b6fa4799b2cd61ae2a1dfcb60d003bd,
branch head c2d1646eef5079707abad11f86fe20a087cea07c (later changes docs only).
Deadline source: 19dde2d84404550ee41a89e23e561beb189139c5, parent c2d1646.

Imported files were checked against remote Git blob identities:
- backend deadline: c66ef2bb1d7dc6aa82c24ae8cd9f0cdcf3616759
- host before output fix: 19112d04d5e4af5e89d6bb948baae02eea67d3dc
- 10 deadline cases: 70f26e860ff60d35f71d14bae0a059265bf871b4
- 4 published-host cases: 8f72e3d6ed06f86b28ac5bdce4daa7db932118fd
- upstream report: aa13495da470ff708e4ca5f85950521fc63263fd

## Minimal composition

Keep Morpheus environment loader, routes, certificate cache, constructors and
fail-closed activation unchanged. Keep the backend's minimum original/current
session and intent deadline checks exactly as imported. Preserve PR66's reviewed
login HTTP output fix (blob 68ed2eb2afcb371509f2ba8fcebc4ce89662165d).
Apply the same buffered-response boundary only to OAuth backend and published
host. Real start_response executes outside exception handlers; output failures
propagate unchanged without a second response, token exchange or storage retry.
No new framework, entrypoint, environment setting, identity or bootstrap path.

## Evidence

All 14 imported deadline cases passed independently before/after composition.
New 6 WSGI fault cases reproduced 5 failures before the output fix; all 6 pass
afterwards. Combined current PR66 329 + imported14 + new6 = 349 PASS, zero skips,
errors or failures. Existing tests include local TCP loopback, but the new host
cases use injected provider/session/storage/certificates. They do NOT establish
real Google consent, PostgreSQL, proxy configuration or deployment readiness.
The upstream report's separate 285-case suite was not reproduced as a whole;
its receipt/family modules are outside this partial checkout and patch scope.
No runtime activation, environment mutation, schema write, publication, deployment,
network provider request or paid CI run occurred in this composition task.

Reproduce in nexus_integrado with the existing dependency environment:

```python
import os
from scripts import run_operator_login_pg_lab as r
result = r.execute_tests(dict(os.environ), r.OFFLINE_MODULES + (
    'test_morpheus_oauth_callback_deadline',
    'test_morpheus_published_oauth_deadline',
    'test_published_oauth_wsgi_boundary'), 349)
print(result.stdout)
print(result.stderr)
raise SystemExit(result.returncode)
```

Set PYTHONPATH=.:tests. The committed shared/manual runner is untouched and still
selects329; this composition's349 is an explicit local command, not a CI claim.
Before any future publication, revalidate remote heads and use the FULL host tree,
not this partial checkout. Review the three changed application paths together.
Activation remains gated by actual saved config, schema/principal provisioning,
trusted HTTPS, registered callbacks and separately authorized real consent.
