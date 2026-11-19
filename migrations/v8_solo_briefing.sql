-- Additive TEST-only queue. Apply once through the private schema owner.
-- This migration neither starts a dispatcher nor grants Calendar CREATE.
BEGIN;
CREATE TABLE IF NOT EXISTS nexus_v7_test.solo_briefings (
    run_id TEXT NOT NULL,
    clinic_id TEXT NOT NULL,
    sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
    offer_ref TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('PREVIEW','SCHEDULED')),
    operation_ref TEXT NOT NULL,
    slot_id TEXT NOT NULL,
    not_before TIMESTAMPTZ NOT NULL,
    deadline TIMESTAMPTZ NOT NULL,
    payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN (
        'NOT_SCHEDULED','PENDING','ATTEMPTED','ACCEPTED','DELIVERED',
        'FAILED','UNKNOWN','CANCELLED','EXPIRED')),
    provider_digest TEXT CHECK (provider_digest ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempted_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    delivery_observed_at TIMESTAMPTZ,
    PRIMARY KEY (run_id,offer_ref,kind),
    UNIQUE (run_id,clinic_id,sender_digest,provider_digest),
    FOREIGN KEY (run_id,clinic_id,sender_digest)
        REFERENCES nexus_v7_test.conversations(run_id,clinic_id,sender_digest),
    FOREIGN KEY (run_id,offer_ref) REFERENCES nexus_v6_test.offers(run_id,offer_ref),
    FOREIGN KEY (run_id,operation_ref) REFERENCES nexus_v6_test.bookings(run_id,operation_ref),
    CHECK (kind<>'SCHEDULED' OR not_before=deadline-interval '10 minutes'),
    CHECK (state NOT IN ('ATTEMPTED','ACCEPTED','DELIVERED','FAILED','UNKNOWN','CANCELLED')
           OR attempted_at IS NOT NULL),
    CHECK (state NOT IN ('ACCEPTED','DELIVERED') OR provider_digest IS NOT NULL),
    CHECK (state<>'DELIVERED' OR delivery_observed_at IS NOT NULL)
);
REVOKE ALL ON nexus_v7_test.solo_briefings FROM PUBLIC;
GRANT SELECT,INSERT,UPDATE ON nexus_v7_test.solo_briefings TO nexus_v6_runtime;
-- Verified callbacks may precede the provider response being persisted.
-- Retain only recipient-bound digests/states, then reconcile under the same
-- transaction advisory lock when finish_once publishes the provider digest.
CREATE TABLE IF NOT EXISTS nexus_v7_test.solo_briefing_deliveries (
    run_id TEXT NOT NULL,
    clinic_id TEXT NOT NULL,
    sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
    offer_ref TEXT NOT NULL,
    provider_digest TEXT NOT NULL CHECK (provider_digest ~ '^[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN ('DELIVERED','FAILED')),
    observed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id,clinic_id,sender_digest,offer_ref,provider_digest),
    FOREIGN KEY (run_id,clinic_id,sender_digest)
        REFERENCES nexus_v7_test.conversations(run_id,clinic_id,sender_digest),
    FOREIGN KEY (run_id,offer_ref) REFERENCES nexus_v6_test.offers(run_id,offer_ref)
);
REVOKE ALL ON nexus_v7_test.solo_briefing_deliveries FROM PUBLIC;
GRANT SELECT,INSERT,UPDATE ON nexus_v7_test.solo_briefing_deliveries TO nexus_v6_runtime;
COMMIT;
