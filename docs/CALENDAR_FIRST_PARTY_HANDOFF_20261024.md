# First-party Calendar handoff — local candidate, not deployment proof

Baseline remote `4fd6a68cf50f597fb168f0c77cfb4c2ca2c0e6cf`; local snapshot
`66a5353` was checked against all 498 remote blobs before edits. Receipt fixture
correction is composed separately; this change does not alter receipt code.

## What is wired

Successful supervised login links to `GET /operator/calendar`; it does not start
consent automatically. The static same-origin script obtains the existing
session CSRF through `POST /operator/calendar/session` with exact Origin and
`X-Nexus-Calendar-UI: 1`. The existing trusted resolver requires the HttpOnly
session cookie, current non-revoked session and Calendar-link authorization.
Only CSRF is returned, with no-store/no-CORS; never a bearer, subject or context.
`POST /operator/calendar/start` delegates Origin/CSRF/session/intent validation
to the existing backend and bridges its validated Google redirect to JavaScript.

`GET /oauth/google/callback` keeps its existing redirect URI and backend. Browser
requests accepting `text/html` receive a fixed result page preserving HTTP status
and Set-Cookie; other clients retain the JSON contract. Success requires verified
exchange/binding/storage acknowledgment and explicitly does not prove Calendar
reads or connection. Refusal/expiry/rejection never renders success. Unknown
storage outcomes tell the operator to reconcile, never retry automatically.
Callback script replaces browser-history query; upstream log redaction is still
required. Repeated clicks are latched; back/pageshow permits a deliberate fresh
attempt with a newly fetched proof. No local/session storage or new credential.

## Operational separation and rollout gates

- Enrollment remains independently gated by `NEXUS_GOOGLE_ENROLLMENT_ENABLED`.
- Handoff uses existing `NEXUS_GOOGLE_OAUTH_ENABLED=1` and all required Calendar
  settings, including explicit `NEXUS_GOOGLE_BINDINGS_JSON`. Missing/off stays503.
- Login alone does not consent, read/write Calendar, or enroll a new binding.
- Register the already-existing exact origin + `/oauth/google/callback`; do not
  substitute `/operator/calendar` as OAuth redirect. Origin/proxy must agree.
- Before an authorized redeploy, audit unrelated host smoke/one-shot startup
  flags and query/cookie logging. Nothing here enables or disables those hooks.
- Keep stable existing encryption/index keys. No migration, administrative DSN,
  schema, new grant, runtime privilege or provider scope is introduced here.
- Any rollback is separately authorized. Disabling Calendar gate blocks these
  flows but does not revoke previously issued sessions or provider grants.

## Evidence and limits

New tests execute WSGI adapters, real session resolver with synthetic records,
existing backend/preflight with fake provider/vault, and Node VM JavaScript
fixtures for repeated-click, back/pageshow, failure and history cleanup.
No live Google/Render/PostgreSQL, real browser rendering, durable storage,
operator authority, consent, Calendar read or external delivery is established.
The host reconstruction pin remains: only two routing lines differ from the
verified original host; the old reconstructed blob hash is unchanged.

Independent security review is required before publication. Publication is not
permission to deploy or authorize Google. Real-PG and supervised-ceremony
validation remain the separate owner's work; do not substitute these fixtures.
