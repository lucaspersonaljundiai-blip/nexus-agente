# Approved NIA WhatsApp home menu — issue #236

This change implements the four-action native list from the approved visual
specification. It does not claim the complete image/audio presentation is live.

| Menu action | Existing pilot behavior |
|---|---|
| Agendar consulta | Starts the existing reason/first-visit/exams questionnaire; does not reserve a slot. |
| Remarcar consulta | For an existing booked session, requests the existing protected change prompt. Without that state, gives an explicit no-change response. |
| Cancelar consulta | For an existing booked session, requests the existing protected cancellation prompt. A separate bound confirmation remains mandatory. |
| Outras informações | Returns approved general test information and the same four-action list. No clinic-specific hours/prices are invented. |

The feature is OFF by default. The reviewed integrated host must explicitly
set `NEXUS_NIA_HOME_MENU_ENABLED=1` and retain the existing interactive-send
gate. The active inbound-only receiver is unchanged. No flag was enabled, no
credential was copied and no external message or Calendar operation was made
while implementing this change.

## Native transport and persisted navigation

The payload is a native `interactive/list` with one section, four fixed rows
and the `Ver opções` control. It uses the existing sender and durable text/
interactive claim, not a new endpoint or transport. Home and slot validators
remain distinct: this change does not admit navigation IDs into slot selection
or Calendar confirmation validation. Disabled or malformed persisted menus
are rejected before a claim, never silently downgraded into arbitrary text.

In signed ingress, the explicit host flag selects the new home behavior.
After consent and within the existing finite test window, `NEXUS PILOTO` or
`MENU` presents the list. Non-booked navigation uses the existing session's
`main_menu` stage; it does not create a booking ledger or run DDL. Existing
booked/pending state, selected slot and protected snapshot remain intact when
the menu opens. Disabling the flag allows a saved home session to resume the
legacy questionnaire.

List replies use exact `NXH1.*` navigation IDs. Captions and copied IDs are not
interpreted as taps; wrong-stage choices do not answer a questionnaire or
confirm an offer. Exact typed action labels remain available. These navigation
IDs are intentionally reusable and are not generation-bound booking authority:
even a reopened menu can only request a fresh existing protected operation,
whose separately authenticated confirmation retains all prior checks. No menu
tap alone confirms, reschedules or cancels an appointment.

## Presentation boundaries

Colors and control rendering remain owned by the WhatsApp client. No neon
buttons, verification badge, custom theme or external page is introduced.
The welcome copy identifies NIA and explicitly identifies the test. The
approved image and welcome audio remain separate messages/assets; this list
does not pretend to contain a clickable image or to deliver the full welcome
sequence. No new image asset has been published in this branch.

The existing family sender's owner exclusion is preserved. The authorized
one-owner integrated test path, reviewed runtime permissions/concurrency,
professional approval ordering and speech-input work remain pending. This PR
does not enable a paid/suspended service or bypass those restrictions.

## Validation

548 selected regression tests ran: **547 PASS, one SKIP**. There are 18 new menu
tests covering exact copy/structure and all four options; malformed payloads;
signed WSGI flag forwarding and forged-signature rejection; same-transaction
event/payload persistence; navigation into the real questionnaire; existing
change-prompt delegation; booked-state preservation; closed windows; STOP;
disabled-feature recovery; and the existing sender's commit-before-HTTP path
with one mocked uncertain send and no retry. Existing family, audio, webhook
and operator regressions also pass. The pre-existing concurrent PostgreSQL
lease test remains skipped because this host forbids listening Unix sockets.

These are offline integration/contract tests, not live WhatsApp rendering,
real Calendar change or complete repository/security-review evidence.
Issue #236 stays open until the image/audio/list presentation and responses
have been verified on the authorized test handset.

Primary protocol references:
- Meta's official list-message example: https://www.postman.com/meta/whatsapp-business-platform/request/r3ufenw/send-list-message
- Meta-hosted interactive object reference (archived SDK, payload reference only): https://whatsapp.github.io/WhatsApp-Nodejs-SDK/api-reference/types/InteractiveObject/
