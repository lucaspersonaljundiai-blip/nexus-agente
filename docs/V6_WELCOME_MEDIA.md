# V6 welcome image and recorded audio

Implementation defaults OFF. The authorized one-time media migration and real
runtime ACL/asset preflights have completed. No upload or media SEND has been
executed. The existing V5 media registries, roles, attempt ledgers and
family preference flags are not used or enabled.

## Exact assets

| Asset | Original bytes | SHA-256 |
| --- | ---: | --- |
| Welcome PNG | 1,921,134 | `b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1` |
| Welcome MP3, clip 1 | 220,020 | `03ece5c6fc158abd2a23d14d5eff83fc654a8880ee6486f6a1facea0c7032bcd` |

The loader reads the existing 32 image parts and six audio archive parts from
the checkout, checks the archive SHA-256, reads only the exact welcome member
without extracting ZIP files, and verifies each asset's size/hash before any
claim or provider effect. Both original assets were actually verified locally.
This is byte-integrity verification, not a new listening/transcription review.
The other 29 recordings and patient voice transcription are not activated.

## Private flow

The existing solo driver first sends the slot buttons. After the first signed
click is committed and the confirmation text is accepted by Meta, the optional
sidecar uploads/sends the welcome image and then uploads/sends the welcome MP3.
That per-run signed choice is required; a proactive media call without it or
without the accepted paired text is denied. The second click and real Google
receipt still independently gate booking and its final text receipt.

`NEXUS_V6_WELCOME_MEDIA_APPROVED=YES` is required in the protected private CLI
environment, in addition to the existing finite pilot authorization. Default
OFF performs no media claims/uploads/sends. Only the pinned solo recipient and
the existing exclusively verified V6 test line are accepted.

Every UPLOAD and SEND has a unique durable ATTEMPTED row committed first, a
real existing V6 provider-I/O lease, current run/offer/policy checks, and fresh
Meta line verification immediately before provider I/O. The existing bounded
multipart/Meta transport is reused without calling its legacy registry/sender.
No SQL transaction stays open over HTTP. Completed sends store only receipt
HMACs, which can be matched to the sanitized Meta delivery observations.

Any old claim or uncertain outcome blocks another call; there is no automatic
media retry. Media failure preserves the text/button booking flow. ATTEMPTED or
UNKNOWN media evidence prevents CLOSED and any fresh prepare until reconciled;
STOP still holds the run and revokes its own CREATE permission. Accepted upload
and send prove only Meta acceptance, never delivery or playback on the handset.

## Required activation steps

1. Obtain the concrete pilot approval covering the new isolated media table,
   its runtime privileges and uploading/sending these exact originals to Meta
   WhatsApp for the solo recipient. The prior pilot ended; do not silently
   reuse its expired operational window or CREATE receipt.
2. The private owner applied `migrations/v6_welcome_media_attempts.sql` once on
   2026-11-17, with V6 runs closed. Do not rerun; verify the installed table.
   It adds
   only `nexus_v6_test.media_attempts`, grants SELECT/INSERT/UPDATE to the existing
   V6 runtime, and denies PUBLIC. No DELETE/TRUNCATE/ownership/schema CREATE is
   granted. Existing tables and V5 journals are preserved. Do not rerun.
3. Deploy the reviewed media branch to the existing private worker. Keep its
   service start command inert. Provide the finite fresh pilot configuration,
   required temporary Google/Meta/digest inputs, and the private media flag.
   Enable the public sanitized delivery audit only with its exact new pilot
   binding/key. Never expose Google keys or owner DSN to the public ingress.
4. Run the asset preflight privately, then the explicit prepare/run procedure
   from `V6_PRIVATE_SOLO_PILOT.md`. Do not start a new run merely because the
   prior message's handset delivery remains unknown.
5. Observe the two clicks, media/booking/receipt results, and independent DB
   evidence; reconcile uncertainty rather than retrying. Remove temporary
   configuration including the media and status-audit flags and suspend the
   private worker after the pilot. No new paid service is required.

## Validation

149 V6 tests passed locally on 2026-11-17. Twelve added tests cover the actual
pinned original asset bytes plus simulated media claim/lease/provider ordering,
replay denial, unknown/rejected upload, revocation during Meta verification,
missing/overbroad table ACL, absent click/paired text, media-aware STOP/prepare,
and driver ordering. Simulations do not prove provider delivery or end-to-end
Google booking.

## Real activation checkpoint, 2026-11-17

Private deployment `7c81b21f8bce2a8948fc765240c466edd14bd4a6` verified the original
asset bytes on the server, applied the media migration once (SHA-256
`32f192e7160478cab2238efd3b86b05c6a87e9eb751dfaba4d4ee4974f5f188a`), and passed
the actual restricted runtime ACL preflight. Google refresh completed and the
new pilot prepared with policy revision 8. One SLOT menu was accepted by Meta;
no signed click arrived, so there were zero media attempts and zero bookings.
Explicit STOP and independent PostgreSQL readback confirmed CLOSED, relay
false, zero ACTIVE leases and all four policy flags false. Temporary private
and public pilot configuration was removed; the private worker was suspended.
No media upload/SEND or Calendar CREATE was performed.

The live Meta app panel reports the app unpublished and warns that unpublished
apps receive only dashboard test webhooks, withholding production data even
for app-role users. Its Publish page has a disabled Publish button and requires
a public privacy-policy URL. This is a platform gate to resolve/validate before
another identical pilot, not proof of handset delivery/failure. No publication,
legal acceptance or production phone registration was performed. Source UI
URLs and sanitized evidence are recorded in issue #285 comment 6946270720.
