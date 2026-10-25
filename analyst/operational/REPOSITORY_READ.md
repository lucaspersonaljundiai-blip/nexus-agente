# I2: one authorized private issue read

Prepared after AT054 verified GitHub identity on the existing Render diagnostic
service. This revision is default-off and has not been deployed or exercised
with private-repository permissions. It does not activate the command bridge,
worker, database, publication, acknowledgement or polling.

## Exact scope

| Field | Pinned value |
|---|---|
| Account | lucaspersonaljundiai-blip / 345058825 |
| Repository | lucaspersonaljundiai-blip/nexus-agente / 1426373984 |
| Issue | 128 / 6024805635 |
| Audience | nexus-github-diagnostico.repository-read.v1 |
| Administrative path | /admin/github-repository-read |
| Service | nexus-github-diagnostico / srv-dbf43h8m7kps73fmmo30 |

Repository and issue IDs/private status were read from GitHub REST via the
existing connector on 25 October 2026. That connector read is not evidence that
the Render capability can read the repository.

The one signed operation performs at most three sequential GETs using the SAME
snapshotted header: /user, /repos/lucaspersonaljundiai-blip/nexus-agente, and that
repository's /issues/128. Each mismatch/error stops the sequence. It checks
account login/ID, repository name/ID/private=true/canonical URL and issue
ID/number/repository URL/canonical URL, excluding pull requests. It returns only
status, http_status, account_matches, repository_matches and issue_matches.
Titles, bodies, user profiles and tokens are never returned or logged.

The signature uses a distinct domain and operation and binds the account,
repository IDs, issue IDs, audience, unique authorization ID and <=60s lifetime.
The existing admission gate supplies signature verification, expiry, bounded
request parsing, one concurrent request and replay cache. Repository mode has
one attempt per process, including failed attempts. Restart clears the cache;
this is NOT a durable exactly-once guarantee. The private signer lives only in
the external temporary process, with its existing 600s lifetime and one issue
attempt. Only the public key goes to Render.

## Permission decision, not yet applied

The existing fine-grained PAT was authorized only for identity and currently has
no private repository access. Operator approval must explicitly cover expanding
it to the selected repository above with **Issues: read**, plus mandatory
**Metadata: read**, retaining its existing expiration on 26 October 2026. No
Contents, write, administration, workflow, other repository or organization
permission is needed. GitHub grants Issues:read at REPOSITORY scope; the API
credential could read other issues in that repository, although this executable
is pinned to issue128. Do not claim the token itself has per-issue permissions.

Using the existing token avoids generating/copying another credential. Recheck
its identity as the first step of this operation. If expired, revoked, or the UI
requires an unapproved replacement, stop and present that concrete change.
Do not recover tokens from deployment/connector sessions.

Official permission references checked during preparation:
- https://docs.github.com/en/rest/issues/issues#get-an-issue
- https://docs.github.com/en/rest/repos/repos#get-a-repository

## Concrete activation package

1. Obtain action-time approval for the specific permission expansion, this
   deployment and one read-only operation, and the final credential retirement.
2. Keep the existing service Free, one instance, autoDeploy OFF and additional
   pipeline spend cap US$0. Pin the reviewed commit; do not trigger on an old ref.
   Base for rollback: PR146 bfa8cf3d37e29332d4469390ccccf28cc4996296,
   deploy dep-dbf6gvgae00c73ev25n0. Do not re-run AT054.
3. Existing build and /health are unchanged:
   `python -m pip install -r nexus_integrado/requirements-hosted-demo.txt`
4. Use the same launcher/server with this explicit start command:
   `python -B -m analyst.operational.identity_launcher --enable --repository-read --host-policy /etc/secrets/identity-policy.json --secret-file /etc/secrets/github-user-capability --render-projected-secret`
5. Start an EXTERNAL `RepositoryReadIssuer(enabled=True, audience=AUDIENCE,
   account_login='lucaspersonaljundiai-blip', account_id=345058825)` with core
   dumps disabled. Save its public_policy() in identity-policy.json with Save
   only. The file schema remains the same five public fields; repository/issue
   are pinned in code and the signature. Never print/persist the envelope/key.
6. Deploy once and verify exact SHA and LIVE. Execute externally:
   `identity_transport.run_once(issuer, RepositoryHTTPS(enabled=True), authorization_id=unique_id)`.
   Health is checked before signing. Child process has a30s deadline (identity
   client stays20s); existing proxy/CA selection and TLS checks are preserved.
   Submit has a20s socket timeout. Server outbound calls retain5s per-socket
   timeout and64KiB per response; these are NOT a total wall deadline. Client
   cancellation cannot undo/cancel a GET already admitted on the server.
7. Accept only status=verified, http_status=200 and all three matches=true.
   Record deployment/SHA/time/attempt ID and these sanitized fields. Unknown
   outcome is a stop, never permission to resend. Close the issuer in all cases.
8. Retire the temporary capability under the explicit authorization: revoke
   the dedicated PAT and verify its absence, remove the designated Secret File
   (Save only), and deploy the SAME code without --enable/--secret-file:
   `python -B -m analyst.operational.identity_launcher --repository-read`.
   This closes the administrative route and prevents reading a capability.
   Verify deployed configuration and GET /admin/github-repository-read returns
   503/disabled; no new signed POST. Mark CREDENTIAL_RETIRED only after these
   actual state checks. Do not delete other credentials or resources.

Rollback restores the known code/configuration but is itself a deploy and does
not remove tokens or Secret Files. If the temporary token is retired, rollback
must remain default-off; do not silently create another token or key.

## Validation

`python -B -m unittest analyst.operational.test_repository_read analyst.operational.test_identity_admin analyst.operational.test_identity_server analyst.operational.test_identity_launcher analyst.operational.test_identity_issuer analyst.operational.test_identity_transport -v`

38 tests passed:9 new repository cases and29 relevant regressions. The new
composition verifies the real signature, host policy, private pipe and bounded
HTTP server on loopback with fake GitHub responses. No external request, real
key generation, PAT, deployment or permissions were used by these tests.

The issuer/transport and their original tests/documentation are carried from
PR144 SHA32ab51685957b560a6dfef2cdeaeb49e93b47ed2 into this branch. Small host-only
extension hooks keep the existing identity mode unchanged while giving the
repository operation its own domain, binding, child module and result contract.

## Next gate remains separate

I2 does not provide command authorization, write permission, an external
Skynet executor identity, a durable store or readback. Reuse the existing PR135
bridge for future command work. SQLite in a Free Render ephemeral filesystem
does not prove persistence after restart; resolve real principals and durable
storage before claiming Analista-to-Skynet execution/acknowledgement.
