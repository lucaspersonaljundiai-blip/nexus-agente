-- Explicit migration proposal only. No grants, identities or data installed.
-- Existing family confirmation provenance + roster + CREATE v2 required.
BEGIN;
CREATE TABLE nexus_family_button_receipts (
 clinic_id TEXT NOT NULL, family_event_digest TEXT NOT NULL CHECK(family_event_digest ~ '^[0-9a-f]{64}$'),
 family_contact_digest TEXT NOT NULL CHECK(family_contact_digest ~ '^[0-9a-f]{64}$'),
 meta_locator BYTEA NOT NULL UNIQUE CHECK(octet_length(meta_locator)=32),
 received_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL,
 PRIMARY KEY(clinic_id,family_event_digest),
 UNIQUE(clinic_id,family_event_digest,family_contact_digest)
);
CREATE TABLE nexus_family_button_confirmations (
 clinic_id TEXT NOT NULL, operation_id TEXT NOT NULL, booking_id TEXT NOT NULL,
 source_event_digest TEXT NOT NULL, contact_digest TEXT NOT NULL,
 roster_id TEXT NOT NULL, roster_revision BIGINT NOT NULL,
 offer_json TEXT NOT NULL CHECK(octet_length(offer_json) BETWEEN 1 AND 8192),
 binding_json TEXT NOT NULL CHECK(octet_length(binding_json) BETWEEN 1 AND 16384),
 intent_fingerprint TEXT NOT NULL CHECK(intent_fingerprint ~ '^[0-9a-f]{64}$'),
 confirmation_ref TEXT NOT NULL UNIQUE, execution_fence BIGINT NOT NULL UNIQUE CHECK(execution_fence>0),
 confirmed_at TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(clinic_id,operation_id), UNIQUE(clinic_id,booking_id), UNIQUE(clinic_id,source_event_digest),
 FOREIGN KEY(clinic_id,source_event_digest,contact_digest)
   REFERENCES nexus_family_button_receipts(clinic_id,family_event_digest,family_contact_digest),
 FOREIGN KEY(clinic_id,source_event_digest,contact_digest)
   REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(roster_id,roster_revision)
   REFERENCES nexus_test_participant_admin_v1.roster_revisions(roster_id,revision)
);
REVOKE ALL ON nexus_family_button_receipts,nexus_family_button_confirmations FROM PUBLIC;
-- Custody role: INSERT/SELECT only. No UPDATE/DELETE/TRUNCATE/ownership/bypass.
-- All hold/provenance mutations use common clinic/professional lock.
COMMIT;
