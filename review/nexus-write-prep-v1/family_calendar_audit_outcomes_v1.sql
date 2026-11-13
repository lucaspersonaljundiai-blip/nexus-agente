-- Explicit PostgreSQL migration; never execute from request handling.
-- Prerequisite: family_pilot_migration bootstrap, including its original audit CHECK.
-- Apply before enabling Calendar ingest. Missing/renamed constraint aborts;
-- no IF EXISTS and no runtime fallback that silently weakens audit validation.
BEGIN;
LOCK TABLE nexus_family_pilot_audit IN ACCESS EXCLUSIVE MODE;
ALTER TABLE nexus_family_pilot_audit
  DROP CONSTRAINT nexus_family_pilot_audit_outcome_check;
ALTER TABLE nexus_family_pilot_audit
  ADD CONSTRAINT nexus_family_pilot_audit_outcome_check CHECK (outcome IN (
    'before_open','after_close','waiting_consent',
    'consented','opted_out','prompt','confirmed',
    'slot_conflict','doctor_view','delivery_status',
    'calendar_unavailable','calendar_pending','calendar_prompt'
  ));
COMMIT;

