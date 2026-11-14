# Native menu through the existing authorized owner/operator identity

The family sender deliberately excludes the owner's number. Do not remove
that exclusion or fabricate a family enrollment to run a personal test.

`operator_home_menu.send_home_menu_once` supplies an internal default-off path
for the operator's already configured exact destination. It requires the
existing operator configuration, the fixed Meta test phone, exact equality
between the operator destination and protected owner number, the separate
`NEXUS_OPERATOR_HOME_MENU_ENABLED=1` flag and a current authority recheck.
The private caller must hold its actual finite test authority through I/O;
a Boolean, callback or command-line flag does not create such authority.

Only the exact approved #236 home list can be sent. There is no arbitrary
destination, message, URL, upload or recipient parameter. The existing public
operator endpoint remains text-only and continues rejecting interactive JSON.
No new public route, family role, credentials, migration or runtime grant is
introduced by this helper.

The existing operator ledger commits the claim before one Meta request.
The payload has its own HMAC domain; existing/uncertain requests cannot be
replayed. Authorization loss after claiming retains the consumed attempt.
Private callers can seal the provider reference through the existing protected
receipt-sink pattern. A failed receipt sink retains acceptance uncertainty,
not permission to resend. Provider acceptance remains distinct from delivery.
The transport factory is a trusted internal dependency, never request JSON;
the private main-thread executor may supply its existing hard-bounded transport.

Eight focused tests exercise actual existing SQLite attempt/result transactions
and mocked Meta I/O: exact native payload and destination; commit before HTTP;
duplicate, unknown and rejected results; authorization loss; failed private
receipt persistence; owner/phone/feature gates; and unchanged text-only public
API. This is a sender component, not an activated private run or proof of
handset rendering, menu-reply ingestion, complete welcome-image/audio sequencing
or booking integration. No Meta message or credential copy was performed.

The earlier concurrent PostgreSQL test has now passed on the existing free
private Render build, with all protected variables stripped before installation
and testing. The published SQL-test quoting discrepancy was corrected across
PRs #235, #237 and #238. The corrected published #238 revision ran all 548
previous targeted tests with zero failures/skips. Sanitized remote evidence
and the regression including this new helper are recorded separately.
