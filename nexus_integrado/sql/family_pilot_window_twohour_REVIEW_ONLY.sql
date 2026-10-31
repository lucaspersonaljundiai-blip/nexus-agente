-- REVIEW ONLY. No execution is authorized by this artifact.
-- Source runtime: 2d9c983b7db11b8b3b546bef1964d0343cb2b510.
-- Explicit operator must approve schema/target before producing an applied migration.
-- Default ROLLBACK is deliberate. No window is extended/reopened, no grant changed.
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '10s';
ALTER TABLE nexus_family_pilot_window
    ADD COLUMN duration_seconds INTEGER NOT NULL DEFAULT 300;
ALTER TABLE nexus_family_pilot_window
    ADD CONSTRAINT finite_duration_only CHECK (
        duration_seconds IN (300,7200)
        AND closes_at=opens_at + duration_seconds * INTERVAL '1 second');
-- Add/validate new constraint BEFORE removing old protection.
ALTER TABLE nexus_family_pilot_window DROP CONSTRAINT five_minutes_only;
-- Historical rows retain exact opens_at/closes_at and duration_seconds=300.
-- No INSERT/UPDATE/DELETE, no existing clinic reset and no policy/grant changes.
-- History and revision support in the SAME review transaction.
ALTER TABLE nexus_family_pilot_window ADD COLUMN active_run_id TEXT;
CREATE TABLE nexus_family_pilot_window_history (
    run_id TEXT PRIMARY KEY,
    clinic_id TEXT NOT NULL,
    opens_at TIMESTAMPTZ NOT NULL,
    closes_at TIMESTAMPTZ NOT NULL,
    duration_seconds INTEGER NOT NULL CHECK (duration_seconds IN (300,7200)),
    source_created_at TIMESTAMPTZ NOT NULL,
    previous_run_id TEXT REFERENCES nexus_family_pilot_window_history(run_id),
    actor_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    CHECK (closes_at=opens_at+duration_seconds*INTERVAL '1 second'),
    UNIQUE(clinic_id,run_id)
);
CREATE FUNCTION nexus_reject_window_history_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
    RAISE EXCEPTION 'Window history is immutable';
END $$;
CREATE TRIGGER immutable_window_history BEFORE UPDATE OR DELETE
ON nexus_family_pilot_window_history FOR EACH ROW
EXECUTE FUNCTION nexus_reject_window_history_mutation();
CREATE TRIGGER immutable_window_history_truncate BEFORE TRUNCATE
ON nexus_family_pilot_window_history FOR EACH STATEMENT
EXECUTE FUNCTION nexus_reject_window_history_mutation();
ALTER TABLE nexus_family_pilot_window ADD CONSTRAINT active_run_evidence
    FOREIGN KEY (clinic_id,active_run_id)
    REFERENCES nexus_family_pilot_window_history(clinic_id,run_id);
-- No changes to existing opens/closes, no row deletion, no grants.
ROLLBACK;
