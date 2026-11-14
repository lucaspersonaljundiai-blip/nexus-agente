# NIA recorded audio: private test integration

The existing operator sender only accepts text. This change adds internal,
default-off recorded-audio delivery while retaining that sender's exact-recipient
restriction, durable attempt claim, result handling and signed receipt ledger.
The public send endpoint remains text-only. No service has been deployed or
enabled by this change.

## Supplied assets and catalog

All 30 owner-supplied MP3 recordings are included, byte-for-byte, in the private
asset bundle. The six base64 parts avoid a single oversized repository text
file. The archive SHA-256 is
`d425a60f0341145636dc5a0b4ad4b3895b78b5bfc00203d8b37bc8dfd082157f`.
The catalog is pinned separately to
`c12bc61fb3655ea36552fe0180227f409cb61f0246d1bb17b4b6b26597fbdc5f`.
The loader accepts only the expected 30 clip IDs, fixed local file paths, sizes
and content hashes. It never uses a client-supplied media URL or public audio host.
The supplied scripts are expected wording, not verified speech transcripts.

## Integration interfaces

`nia_audio.approved_catalog()` returns the pinned catalog.
`MediaRegistry.upload_once()` commits an upload claim before one Meta media
request and records the returned media ID. Existing attempted, unknown or
rejected uploads are not retried. Cache reads require exact content and a
conservative 24-hour local freshness limit; that is our pilot policy, not a
claim about Meta's retention.

`send_recorded_audio_once()` reuses the existing operator outbox attempt and
receipt tables. A trusted state loader must read the actual protected
conversation/booking state; it may not echo request JSON or invent a user
session, consent or Calendar result. The host must hold its existing scheduling
or conversation authority for the entire call, including provider I/O; repeated
snapshots alone are not a transactional lease.

The state must bind clip, recipient, source event, finite deadline and the
accepted accompanying text. Every clip's backend conditions must be met.
Confirmation, change and cancellation audio cannot precede verified database
and Calendar state. Audio is suppressed for text-only preferences and STOP.
Clips inviting spoken input are blocked until the real audio-input integration
exists. Clip 27 is a text-only reference; clip 18 is also blocked pending an
explicitly reviewed final-STOP-ack policy.

The transport uses the fixed Meta test phone, TLS, no proxy or redirects, no
automatic retries, bounded response reads and safe numeric error codes.
Uploads and message sends are distinct requests with distinct durable claims.
The private main-thread harness additionally bounds each provider operation to
15 seconds even if a response trickles.

## Concrete private acceptance prepared

`scripts/private_nia_audio_pilot.py` is prepared for the existing FREE
`nexus-pilot-private-setup` service and exact `nexus_whatsapp_inbox_teste`
database/admin role through TLS/SCRAM. It requires a real committed signed
inbound from the sole allowed owner within 24 hours and a new immutable
20-minute private approval. It does not reuse the consumed Calendar probe grant.

After specific owner approval of temporary credential custody:

1. Copy only the necessary protected Meta test-line configuration from the
   existing services to the private setup service. Do not copy old DSNs or
   Google/operator credentials. The Meta access token source is the suspended
   `nexus-whatsapp-webhook-probe`; leave that paid service suspended. Use the
   CURRENT inbound service's exact owner/digest-key/clinic binding.
2. Strip the temporary Meta access token, digest key and recipient from the
   static server start environment before any deployment. Auto-deploy stays off.
3. Run the finite preparation command below once, then upload the 30 assets.
   A provider rejection, ambiguous result or uncertain COMMIT stops the task.
4. Send exactly one technical text and one welcome audio to the existing allowed
   owner. No consultation is confirmed, no Calendar operation occurs, and no
   other participant is contacted.
5. Correlate signed Meta status fingerprints already committed by the unchanged
   narrow public inbox to the encrypted provider receipt. Accepted is distinct
   from delivered/read; never substitute a successful HTTP request for delivery.
6. Remove temporary Meta configuration, restore the inert build command, verify
   cleanup and record sanitized results. Never resume a paid worker.

Prepared commands, for the private maintenance build only:

```
python scripts/private_nia_audio_pilot.py --prepare-approved NIA-30-UPLOAD-ONE-WELCOME-20M-20261114
python scripts/private_nia_audio_pilot.py --upload
python scripts/private_nia_audio_pilot.py --send-welcome
python scripts/private_nia_audio_pilot.py --receipt
```

These flags are accident guards, not proof of consent. The authenticated private
host and the owner's actual approval remain the administrative authority.
Never run preparation again to clear an uncertain attempt. Expired approval,
expired/rejected token and interrupted runs require private reconciliation and
an explicitly reviewed new attempt; none of these have automatic recovery.

## Limits

This is an outbound recorded-audio integration and a prepared finite acceptance
harness. It does not implement patient STT, TTS, free-form NIA dialogue, prior
professional approval, autonomous family booking, reminders or waitlists.
It does not bind the new sender to the presently inactive integrated dialogue
host. Those flows must supply real state and lock authority before activation.
The public inbound-only isolation and family owner-recipient rejection are
unchanged. General service activation, production use and clinical data remain
outside this private probe. Independent review is still outstanding.

## Primary protocol references

- Meta's maintained Postman collection: https://www.postman.com/meta/whatsapp-business-platform/request/2fuw5le/upload-audio
- Meta's WhatsApp Business media upload example and MIME limits: https://whatsappbusiness.com/blog/media-messages-via-app/
- Meta-hosted audio message contract (archived SDK; used only as a payload reference): https://whatsapp.github.io/WhatsApp-Nodejs-SDK/api-reference/messages/audio/

No SDK was installed from the archived project; the transport uses Python's
standard TLS/HTTP client and the configured Graph API version.
