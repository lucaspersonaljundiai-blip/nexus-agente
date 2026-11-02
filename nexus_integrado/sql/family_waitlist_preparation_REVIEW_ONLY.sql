-- REVIEW ONLY. New ledger, never Meta outbox/reservation. Explicit deployment
-- approval must bind private_owner, pilot_clinic and pilot_run; no default IDs.
-- Provisional FIFO is DB joined_at + immutable identity sequence, not urgency.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='30s';
SET LOCAL search_path=public,pg_catalog;
SELECT current_user=:'private_owner' AND current_user<>'nexus_pilot_runtime_v1' AS owner_ok \gset
\if :owner_ok
\else
ROLLBACK;
SELECT 1/0;
\endif
CREATE TABLE nexus_family_waitlist_entries (
 clinic_id TEXT NOT NULL, run_id TEXT NOT NULL, contact_digest TEXT NOT NULL CHECK(contact_digest~'^[0-9a-f]{64}$'),
 source_event TEXT NOT NULL, action TEXT NOT NULL CHECK(action='join'),
 joined_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 sequence BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
 config_sha TEXT NOT NULL CHECK(config_sha~'^[0-9a-f]{64}$'),
 calendar_id TEXT NOT NULL, professional_id TEXT NOT NULL, unit_id TEXT NOT NULL, service_id TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'active' CHECK(state IN ('active','left','invalidated','prepared')),
 withdrawal_event TEXT,
 PRIMARY KEY(clinic_id,run_id,contact_digest), UNIQUE(clinic_id,source_event),
 FOREIGN KEY(clinic_id,run_id) REFERENCES nexus_family_pilot_window_history(clinic_id,run_id),
 FOREIGN KEY(clinic_id,source_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(clinic_id,withdrawal_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
);
CREATE TABLE nexus_family_waitlist_vacancies (
 clinic_id TEXT NOT NULL, run_id TEXT NOT NULL, operation_id TEXT NOT NULL, booking_id TEXT NOT NULL,
 booking_revision BIGINT NOT NULL CHECK(booking_revision IN (1,2)),
 calendar_id TEXT NOT NULL, professional_id TEXT NOT NULL, unit_id TEXT NOT NULL, service_id TEXT NOT NULL,
 starts_at TIMESTAMPTZ NOT NULL, ends_at TIMESTAMPTZ NOT NULL CHECK(ends_at>starts_at),
 source_digest TEXT NOT NULL CHECK(source_digest~'^[0-9a-f]{64}$'),
 released_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','prepared','closed','unknown')),
 PRIMARY KEY(clinic_id,operation_id), UNIQUE(clinic_id,run_id,operation_id),
 FOREIGN KEY(clinic_id,run_id) REFERENCES nexus_family_pilot_window_history(clinic_id,run_id),
 FOREIGN KEY(clinic_id,operation_id) REFERENCES morpheus_changes_v1.applied_events(clinic,operation_id),
 FOREIGN KEY(clinic_id,booking_id,booking_revision) REFERENCES morpheus_changes_v1.applied_events(clinic,booking,revision)
);
CREATE TABLE nexus_family_waitlist_preparations (
 clinic_id TEXT NOT NULL, run_id TEXT NOT NULL, operation_id TEXT NOT NULL, contact_digest TEXT NOT NULL,
 source_event TEXT NOT NULL, slot_digest TEXT NOT NULL CHECK(slot_digest~'^[0-9a-f]{64}$'),
 binding_json TEXT NOT NULL CHECK(length(binding_json)<=8192),
 prepared_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(), expires_at TIMESTAMPTZ NOT NULL,
 state TEXT NOT NULL DEFAULT 'prepared' CHECK(state IN ('prepared','invalidated','expired','unknown')),
 CHECK(expires_at>prepared_at AND expires_at<=prepared_at+interval '300 seconds'),
 PRIMARY KEY(clinic_id,operation_id), UNIQUE(clinic_id,run_id,contact_digest),
 UNIQUE(clinic_id,run_id,contact_digest,slot_digest),
 FOREIGN KEY(clinic_id,run_id,operation_id) REFERENCES nexus_family_waitlist_vacancies(clinic_id,run_id,operation_id),
 FOREIGN KEY(clinic_id,run_id,contact_digest) REFERENCES nexus_family_waitlist_entries(clinic_id,run_id,contact_digest),
 FOREIGN KEY(clinic_id,source_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
);
CREATE FUNCTION nexus_waitlist_immutable_v1() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP IN ('DELETE','TRUNCATE') THEN RAISE EXCEPTION 'Waitlist history is immutable'; END IF;
 IF TG_TABLE_NAME='nexus_family_waitlist_entries' THEN
  IF (to_jsonb(NEW)-'state'-'withdrawal_event') IS DISTINCT FROM (to_jsonb(OLD)-'state'-'withdrawal_event')
    OR NOT ((OLD.state='active' AND NEW.state IN ('left','invalidated','prepared'))
            OR (OLD.state='prepared' AND NEW.state IN ('left','invalidated')))
    OR (NEW.state='left' AND (NEW.withdrawal_event IS NULL OR OLD.withdrawal_event IS NOT NULL))
    OR (NEW.state<>'left' AND NEW.withdrawal_event IS DISTINCT FROM OLD.withdrawal_event)
  THEN RAISE EXCEPTION 'Invalid immutable waitlist entry transition'; END IF;
 ELSIF TG_TABLE_NAME='nexus_family_waitlist_vacancies' THEN
  IF (to_jsonb(NEW)-'state') IS DISTINCT FROM (to_jsonb(OLD)-'state')
    OR NOT ((OLD.state='pending' AND NEW.state IN ('prepared','closed','unknown'))
            OR (OLD.state='prepared' AND NEW.state IN ('closed','unknown')))
  THEN RAISE EXCEPTION 'Invalid vacancy transition'; END IF;
 ELSE
  IF (to_jsonb(NEW)-'state') IS DISTINCT FROM (to_jsonb(OLD)-'state')
    OR OLD.state<>'prepared' OR NEW.state NOT IN ('invalidated','expired','unknown')
  THEN RAISE EXCEPTION 'Invalid preparation transition'; END IF;
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER waitlist_entry_immutable BEFORE UPDATE OR DELETE ON nexus_family_waitlist_entries FOR EACH ROW EXECUTE FUNCTION nexus_waitlist_immutable_v1();
CREATE TRIGGER waitlist_entry_no_truncate BEFORE TRUNCATE ON nexus_family_waitlist_entries FOR EACH STATEMENT EXECUTE FUNCTION nexus_waitlist_immutable_v1();
CREATE TRIGGER waitlist_vacancy_immutable BEFORE UPDATE OR DELETE ON nexus_family_waitlist_vacancies FOR EACH ROW EXECUTE FUNCTION nexus_waitlist_immutable_v1();
CREATE TRIGGER waitlist_vacancy_no_truncate BEFORE TRUNCATE ON nexus_family_waitlist_vacancies FOR EACH STATEMENT EXECUTE FUNCTION nexus_waitlist_immutable_v1();
CREATE TRIGGER waitlist_preparation_immutable BEFORE UPDATE OR DELETE ON nexus_family_waitlist_preparations FOR EACH ROW EXECUTE FUNCTION nexus_waitlist_immutable_v1();
CREATE TRIGGER waitlist_preparation_no_truncate BEFORE TRUNCATE ON nexus_family_waitlist_preparations FOR EACH STATEMENT EXECUTE FUNCTION nexus_waitlist_immutable_v1();
REVOKE ALL ON FUNCTION nexus_waitlist_immutable_v1() FROM PUBLIC;
ALTER TABLE nexus_family_waitlist_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE nexus_family_waitlist_vacancies ENABLE ROW LEVEL SECURITY;
ALTER TABLE nexus_family_waitlist_preparations ENABLE ROW LEVEL SECURITY;
CREATE POLICY waitlist_entries_scope ON nexus_family_waitlist_entries TO nexus_pilot_runtime_v1
 USING(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run') WITH CHECK(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run');
CREATE POLICY waitlist_vacancies_scope ON nexus_family_waitlist_vacancies TO nexus_pilot_runtime_v1
 USING(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run') WITH CHECK(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run');
CREATE POLICY waitlist_preparations_scope ON nexus_family_waitlist_preparations TO nexus_pilot_runtime_v1
 USING(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run') WITH CHECK(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run');
-- Separate reviewed ACL proposal: execute only with activation approval after
-- isolated PostgreSQL validation and effective-privilege/preimage guards.
-- SELECT all three tables; USAGE entry identity sequence; INSERT explicit
-- columns used by code (never joined_at/sequence/state/prepared_at/released_at);
-- UPDATE entries(state,withdrawal_event), vacancies(state), preparations(state).
-- No DELETE/TRUNCATE/owner/trigger/write-once identity UPDATE or GRANT OPTION.
-- Existing read locks use those narrow update columns; no extra booking writes.
ROLLBACK;
