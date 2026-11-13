# Minimal mobile test reader

Based on LIVE04ca55fb. Default off. Enable only the explicitly authorized test host with NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED=1 after approved private policy and least-privilege SELECT preparation.

The mobile host reuses build_host_reader, the existing authenticated session resolver, protected policy repository, OAuth vault and GET-only Calendar transport. No supervisor, Calendar WRITE, automatic refresh, policy provisioning or schema/ACL changes happen in the web process.

20 offline tests passed: 8 isolated actual-host-function wiring checks and12 actual UI/factory/resolver/reader/parser cases with synthetic persistence and Google. These do not establish live DB/Google success or full WSGI composition. General CI is not claimed green.

Reader rejects invalid session/CSRF, absent/foreign/paused/revoked/expired policy, foreign or near-expired credential, partial provider results, and changes to policy/session during transport. Empty busy results are not available appointments.

Deployment must preserve test service, existing environment and unrelated services. New policy proposed for2hours from private activation; this does not extend login or Google access-token expiry. Rollback disables the feature gate; do not drop policy or credentials automatically. Verify actual24hour read through normal authenticated UI and report only count/status, not event content.
