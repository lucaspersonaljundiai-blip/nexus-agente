-- Apply through the existing private test schema owner, separately from the pilot.
BEGIN;
CREATE TABLE IF NOT EXISTS nexus_v7_test.medical_approvals (
    run_id TEXT NOT NULL,
    clinic_id TEXT NOT NULL,
    sender_digest TEXT NOT NULL,
    offer_ref TEXT NOT NULL,
    selected_slot TEXT NOT NULL,
    confirmation_event_digest TEXT NOT NULL CHECK (confirmation_event_digest ~ '^[0-9a-f]{64}$'),
    approved_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id, clinic_id, sender_digest, offer_ref),
    FOREIGN KEY (run_id, clinic_id, sender_digest)
        REFERENCES nexus_v7_test.conversations(run_id, clinic_id, sender_digest)
);
REVOKE ALL ON nexus_v7_test.medical_approvals FROM PUBLIC, nexus_v6_runtime;
GRANT SELECT ON nexus_v7_test.medical_approvals TO nexus_v6_runtime;
COMMIT;
