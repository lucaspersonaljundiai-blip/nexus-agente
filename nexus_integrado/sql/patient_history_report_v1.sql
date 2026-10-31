-- REVIEW ONLY, requires scoped_history_read_v1.sql. No data/backfill/grants.
-- One signed event can attest only one report, even under concurrent writers.
BEGIN;
ALTER TABLE nexus_history_entries_v1 ADD CONSTRAINT history_report_source_unique_v1
 UNIQUE(clinic_id,source_event_digest);
COMMIT;
