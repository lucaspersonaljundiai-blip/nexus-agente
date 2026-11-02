-- LOCAL REVIEW ONLY: no delivery, hold or reservation. Run/clinic pins require
-- separate approval, preimage/effective ACL checks and isolated PG validation.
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
CREATE TABLE nexus_family_waitlist_handoffs (
 clinic_id TEXT NOT NULL,run_id TEXT NOT NULL,operation_id TEXT NOT NULL,contact_digest TEXT NOT NULL,
 offer_id TEXT NOT NULL CHECK(offer_id~'^[A-F0-9]{32}$'),
 offer_json TEXT NOT NULL CHECK(length(offer_json)<=8192),
 session_sha TEXT NOT NULL CHECK(session_sha~'^[0-9a-f]{64}$'),
 selection_payload TEXT NOT NULL CHECK(length(selection_payload)<=8192),
 acceptance_payload TEXT CHECK(length(acceptance_payload)<=8192),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),expires_at TIMESTAMPTZ NOT NULL,
 state TEXT NOT NULL DEFAULT 'planned' CHECK(state IN ('planned','selected','accepted','invalidated','expired','unknown')),
 selection_event TEXT,selection_delivery_event TEXT,selection_provider_ref TEXT,selected_at TIMESTAMPTZ,
 acceptance_event TEXT,acceptance_delivery_event TEXT,acceptance_provider_ref TEXT,accepted_at TIMESTAMPTZ,
 acceptance_read_ref TEXT,
 PRIMARY KEY(clinic_id,operation_id),UNIQUE(clinic_id,run_id,contact_digest),UNIQUE(clinic_id,offer_id),
 UNIQUE(clinic_id,selection_event),UNIQUE(clinic_id,acceptance_event),
 CHECK(expires_at>created_at AND expires_at<=created_at+interval '300 seconds'),
 CHECK((selection_event IS NULL AND selection_delivery_event IS NULL AND selection_provider_ref IS NULL
         AND selected_at IS NULL AND acceptance_payload IS NULL) OR
       (selection_event IS NOT NULL AND selection_delivery_event IS NOT NULL AND selection_provider_ref IS NOT NULL
         AND selected_at IS NOT NULL AND acceptance_payload IS NOT NULL AND selected_at<expires_at)),
 CHECK((acceptance_event IS NULL AND acceptance_delivery_event IS NULL AND acceptance_provider_ref IS NULL
         AND accepted_at IS NULL AND acceptance_read_ref IS NULL) OR
       (acceptance_event IS NOT NULL AND acceptance_delivery_event IS NOT NULL AND acceptance_provider_ref IS NOT NULL
         AND accepted_at IS NOT NULL AND acceptance_read_ref IS NOT NULL AND selected_at IS NOT NULL
         AND selected_at<=accepted_at AND accepted_at<expires_at AND selection_event<>acceptance_event
         AND selection_delivery_event<>acceptance_delivery_event)),
 CHECK((state='planned' AND selection_event IS NULL AND acceptance_event IS NULL)
     OR (state='selected' AND selection_event IS NOT NULL AND acceptance_event IS NULL)
     OR (state='accepted' AND selection_event IS NOT NULL AND acceptance_event IS NOT NULL)
     OR state IN ('invalidated','expired','unknown')),
 FOREIGN KEY(clinic_id,operation_id) REFERENCES nexus_family_waitlist_preparations(clinic_id,operation_id),
 FOREIGN KEY(clinic_id,run_id,contact_digest) REFERENCES nexus_family_waitlist_entries(clinic_id,run_id,contact_digest),
 FOREIGN KEY(clinic_id,selection_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(clinic_id,selection_delivery_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(clinic_id,selection_provider_ref) REFERENCES nexus_family_reply_refs(clinic_id,provider_ref),
 FOREIGN KEY(clinic_id,acceptance_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(clinic_id,acceptance_delivery_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(clinic_id,acceptance_provider_ref) REFERENCES nexus_family_reply_refs(clinic_id,provider_ref)
);
CREATE FUNCTION nexus_waitlist_handoff_immutable_v1() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP IN ('DELETE','TRUNCATE') THEN RAISE EXCEPTION 'Handoff history is immutable'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'planned' OR NEW.selection_event IS NOT NULL OR NEW.acceptance_event IS NOT NULL
    OR NOT EXISTS(SELECT 1 FROM nexus_family_waitlist_preparations p WHERE p.clinic_id=NEW.clinic_id
      AND p.operation_id=NEW.operation_id AND p.run_id=NEW.run_id AND p.contact_digest=NEW.contact_digest
      AND p.state='prepared' AND NEW.expires_at<=p.expires_at)
  THEN RAISE EXCEPTION 'Exact prepared parent required'; END IF;
 ELSE
  IF (to_jsonb(NEW)-ARRAY['state','selection_event','selection_delivery_event','selection_provider_ref','selected_at',
       'acceptance_payload','acceptance_event','acceptance_delivery_event','acceptance_provider_ref','accepted_at','acceptance_read_ref'])
    IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','selection_event','selection_delivery_event','selection_provider_ref','selected_at',
       'acceptance_payload','acceptance_event','acceptance_delivery_event','acceptance_provider_ref','accepted_at','acceptance_read_ref'])
  THEN RAISE EXCEPTION 'Immutable handoff identity'; END IF;
  IF OLD.state='planned' AND NEW.state='selected' THEN
   IF NEW.selection_event IS NULL OR NEW.acceptance_event IS NOT NULL THEN RAISE EXCEPTION 'Selection required'; END IF;
  ELSIF OLD.state='selected' AND NEW.state='accepted' THEN
   IF (NEW.selection_event,NEW.selection_delivery_event,NEW.selection_provider_ref,NEW.selected_at,NEW.acceptance_payload)
      IS DISTINCT FROM (OLD.selection_event,OLD.selection_delivery_event,OLD.selection_provider_ref,OLD.selected_at,OLD.acceptance_payload)
      OR NEW.acceptance_event IS NULL THEN RAISE EXCEPTION 'Immutable selection'; END IF;
  ELSIF OLD.state IN ('planned','selected','accepted') AND NEW.state IN ('invalidated','expired','unknown') THEN
   IF to_jsonb(NEW)-'state' IS DISTINCT FROM to_jsonb(OLD)-'state' THEN RAISE EXCEPTION 'Terminal identity changed'; END IF;
  ELSE RAISE EXCEPTION 'No replay or reopening'; END IF;
 END IF;
 IF NEW.state IN ('planned','selected','accepted') AND clock_timestamp()>=NEW.expires_at THEN
  RAISE EXCEPTION 'Handoff expired'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER waitlist_handoff_immutable BEFORE INSERT OR UPDATE OR DELETE ON nexus_family_waitlist_handoffs
 FOR EACH ROW EXECUTE FUNCTION nexus_waitlist_handoff_immutable_v1();
CREATE TRIGGER waitlist_handoff_no_truncate BEFORE TRUNCATE ON nexus_family_waitlist_handoffs
 FOR EACH STATEMENT EXECUTE FUNCTION nexus_waitlist_handoff_immutable_v1();
REVOKE ALL ON FUNCTION nexus_waitlist_handoff_immutable_v1() FROM PUBLIC;
ALTER TABLE nexus_family_waitlist_handoffs ENABLE ROW LEVEL SECURITY;
CREATE POLICY waitlist_handoff_scope ON nexus_family_waitlist_handoffs TO nexus_pilot_runtime_v1
 USING(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run') WITH CHECK(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run');
-- ACL PROPOSAL ONLY: SELECT, INSERT exactly the nine explicit columns used by
-- tick (not state/created_at/proof fields); UPDATE only state and the ten proof/
-- acceptance fields used by consume. No DELETE/TRUNCATE/identity UPDATE/owner/
-- trigger/GRANT OPTION. Existing reply refs/receipts SELECT only; no new receipt
-- INSERT grant, emitter, outbox or provider permission is introduced here.
ROLLBACK;
