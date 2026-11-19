-- Explicit private-owner migration. Never run from an import, webhook or START.
-- Append-only provenance; source runs/conversations and their receipts stay intact.
BEGIN;
CREATE TABLE IF NOT EXISTS nexus_v7_test.intake_resumptions (
    target_run_id TEXT PRIMARY KEY,
    source_run_id TEXT NOT NULL,
    clinic_id TEXT NOT NULL,
    sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
    calendar_id TEXT NOT NULL,
    source_revision INTEGER NOT NULL CHECK (source_revision > 0),
    source_state_sha256 TEXT NOT NULL CHECK (source_state_sha256 ~ '^[0-9a-f]{64}$'),
    target_state_sha256 TEXT NOT NULL CHECK (target_state_sha256 ~ '^[0-9a-f]{64}$'),
    transferred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (target_run_id <> source_run_id),
    UNIQUE (source_run_id, clinic_id, sender_digest),
    FOREIGN KEY (source_run_id, clinic_id, sender_digest)
        REFERENCES nexus_v7_test.conversations(run_id, clinic_id, sender_digest),
    FOREIGN KEY (target_run_id, clinic_id, sender_digest)
        REFERENCES nexus_v7_test.conversations(run_id, clinic_id, sender_digest)
);
REVOKE ALL ON nexus_v7_test.intake_resumptions FROM PUBLIC, nexus_v6_runtime;
GRANT SELECT, INSERT ON nexus_v7_test.intake_resumptions TO nexus_v6_runtime;
COMMIT;
