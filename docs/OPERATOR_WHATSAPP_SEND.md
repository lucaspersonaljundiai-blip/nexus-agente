# Operator WhatsApp text sender

An operator can send the approved text to the single configured recipient from
the existing Meta test line. This is separate from clinical scheduling and does
not create appointments or enable family-pilot replies.

## Configuration and activation

Existing credentials stay in Render: `NEXUS_META_ACCESS_TOKEN`,
`NEXUS_META_TEST_CLINIC_ID`, `NEXUS_META_TEST_PHONE_NUMBER_ID`,
`NEXUS_META_CLINIC_PHONE_IDS_JSON`, `NEXUS_META_GRAPH_VERSION`,
`NEXUS_META_EVENT_DIGEST_KEY` and `NEXUS_META_POSTGRES_DSN`.

Set only the new service variables, preserving every other variable:

- `NEXUS_OPERATOR_WHATSAPP_ENABLED=1` activates the authenticated routes.
- `NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO` is the one operator-approved E.164
  recipient, digits only. Never put a real recipient into source or logs.
- `NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256` is the SHA-256 verifier of a new
  independent random secret of at least 32 characters. Keep the actual secret
  only in the operator's private store and supply it as `Authorization: Bearer
  ...`. The server stores only its verifier, never the actual operator token.
- `NEXUS_OPERATOR_WHATSAPP_MIGRATE=1` explicitly enables the additive startup
  migration of the two isolated operator tables. It sends no message.

The migration uses `CREATE TABLE IF NOT EXISTS` and can be repeated on restart.
No DDL runs inside an HTTP request. No existing clinical table is changed.
The only permitted sender phone ID is the existing Meta test number.

## Operations

`POST /operator/whatsapp/send`, authenticated, `Content-Type: application/json`:

```json
{"request_id":"greeting-example-001","to":"<configured-recipient>","text":"<approved-text>"}
```

The text must contain 1–4096 characters. The exact destination and content must
come from the user's approval. No template is substituted and no preliminary
message is sent automatically. Meta's test-recipient verification and messaging
window still apply; an HTTP API endpoint cannot override those requirements.

`GET /operator/whatsapp/status?request_id=greeting-example-001` uses the same
Bearer authentication. This call never sends a message. A request ID is scoped
to the clinic, persisted before external I/O and bound to a keyed digest of the
destination and content. Repeating it cannot resend, even after a timeout,
restart or concurrent POST. Changing its payload returns 409. Do not create a
new ID merely to bypass an unknown, failed or rejected result.

States distinguish `not_attempted`, `attempted`, `accepted`, `rejected`,
`unknown`, `delivered`, `read`, `failed` and `reconciliation_required`.
`accepted` means provider acceptance, not device delivery. Only a signed Meta
status correlated to clinic, sender line, recipient and provider ID confirms
delivery/read. Early and duplicate receipts are retained; later failed receipts
do not erase an already confirmed delivery. Operator receipts pass through the
existing HMAC/clinic validation before recording. Unrelated family receipts
continue through their existing handler.

Outbound requests use fixed HTTPS to graph.facebook.com, no redirects and no
automatic retries. The database retains keyed digests and categorical outcomes,
not message text, raw phone numbers, raw provider IDs or API credentials. Logs
must not include request bodies or authorization headers.

## Validation

Run from `nexus_integrado`:

```sh
PYTHONPATH=. python -m unittest discover -s tests -p test_operator_whatsapp_send.py -v
```

Focused tests use real SQLite transactions as a local SQL substitute and mocked
provider calls. They cover concurrency, replay, changed-payload conflicts,
authentication, recipient restrictions, input validation, missing schema,
unknown/rejected outcomes, crash after external acceptance, receipt-before-send
response, receipt identity, failed receipts and delivery monotonicity.
They do not claim PostgreSQL, Meta or device delivery verification. Deployment
must separately verify startup migration, authenticated status, unauthorized
request rejection, one approved send and its observed provider result.
