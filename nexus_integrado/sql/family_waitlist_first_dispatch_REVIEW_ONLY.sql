-- LOCAL REVIEW ONLY; no grants, migration or service activation performed.
-- Apply only after exact preimage/PG16.15/owner/clinic/run review and authorization.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='30s';
SET LOCAL search_path=public,pg_catalog;
ALTER TABLE nexus_family_pilot_events ADD COLUMN origin_kind TEXT NOT NULL DEFAULT 'legacy'
 CHECK(origin_kind IN ('legacy','waitlist_outbound'));
CREATE TABLE nexus_family_waitlist_first_dispatch (
 clinic_id TEXT NOT NULL,run_id TEXT NOT NULL,operation_id TEXT NOT NULL,event_digest TEXT NOT NULL,
 contact_digest TEXT NOT NULL,recipient_ref TEXT NOT NULL,source_event TEXT NOT NULL,
 payload_sha TEXT NOT NULL CHECK(payload_sha~'^[0-9a-f]{64}$'),expires_at TIMESTAMPTZ NOT NULL,
 generation BIGINT NOT NULL CHECK(generation>=1),created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(clinic_id,operation_id),UNIQUE(clinic_id,event_digest),
 CHECK(created_at<expires_at AND expires_at<=created_at+interval '300 seconds'),
 FOREIGN KEY(clinic_id,operation_id) REFERENCES nexus_family_waitlist_handoffs(clinic_id,operation_id),
 FOREIGN KEY(clinic_id,event_digest,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(clinic_id,run_id,contact_digest) REFERENCES nexus_family_waitlist_entries(clinic_id,run_id,contact_digest),
 FOREIGN KEY(clinic_id,source_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
);
CREATE FUNCTION nexus_waitlist_first_dispatch_guard_v1() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Initial dispatch history is immutable'; END IF;
 IF NOT EXISTS(SELECT 1 FROM nexus_family_waitlist_handoffs h
   JOIN nexus_family_waitlist_recipients r ON r.clinic_id=h.clinic_id AND r.run_id=h.run_id AND r.contact_digest=h.contact_digest
   JOIN nexus_family_pilot_events e ON e.clinic_id=NEW.clinic_id AND e.event_digest=NEW.event_digest
   JOIN nexus_family_pilot_events src ON src.clinic_id=r.clinic_id AND src.event_digest=r.source_event
   WHERE h.clinic_id=NEW.clinic_id AND h.operation_id=NEW.operation_id AND h.run_id=NEW.run_id
     AND h.contact_digest=NEW.contact_digest AND h.state='planned' AND h.expires_at=NEW.expires_at
     AND r.recipient_ref=NEW.recipient_ref AND r.source_event=NEW.source_event AND NEW.expires_at<=r.expires_at
     AND src.origin_kind='legacy' AND src.sender_digest=NEW.contact_digest
     AND e.origin_kind='waitlist_outbound' AND e.sender_digest=NEW.contact_digest
     AND e.delivery_state='queued' AND e.reply_payload=h.selection_payload::jsonb
     AND e.reply_text=(h.selection_payload::jsonb->>'text'))
 THEN RAISE EXCEPTION 'Exact outbound handoff/custody required'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER waitlist_first_dispatch_guard BEFORE INSERT OR UPDATE OR DELETE ON nexus_family_waitlist_first_dispatch
 FOR EACH ROW EXECUTE FUNCTION nexus_waitlist_first_dispatch_guard_v1();
CREATE TRIGGER waitlist_first_dispatch_no_truncate BEFORE TRUNCATE ON nexus_family_waitlist_first_dispatch
 FOR EACH STATEMENT EXECUTE FUNCTION nexus_waitlist_first_dispatch_guard_v1();
CREATE FUNCTION nexus_waitlist_event_origin_guard_v1() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' AND (NEW.origin_kind IS DISTINCT FROM OLD.origin_kind) THEN
   RAISE EXCEPTION 'Event origin is immutable'; END IF;
 IF NEW.origin_kind='waitlist_outbound' AND NOT EXISTS(SELECT 1 FROM nexus_family_waitlist_first_dispatch d
   WHERE d.clinic_id=NEW.clinic_id AND d.event_digest=NEW.event_digest AND d.contact_digest=NEW.sender_digest)
 THEN RAISE EXCEPTION 'Outbound event requires distinct durable dispatch'; END IF;
 RETURN NEW;
END; $$;
CREATE CONSTRAINT TRIGGER waitlist_event_origin_guard AFTER INSERT OR UPDATE ON nexus_family_pilot_events
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION nexus_waitlist_event_origin_guard_v1();
REVOKE ALL ON FUNCTION nexus_waitlist_first_dispatch_guard_v1() FROM PUBLIC;
REVOKE ALL ON FUNCTION nexus_waitlist_event_origin_guard_v1() FROM PUBLIC;
ALTER TABLE nexus_family_waitlist_first_dispatch ENABLE ROW LEVEL SECURITY;
CREATE POLICY waitlist_first_dispatch_scope ON nexus_family_waitlist_first_dispatch TO nexus_pilot_runtime_v1
 USING(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run') WITH CHECK(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run');
-- ACL proposal only: runtime SELECT first_dispatch; INSERT exactly ten explicit
-- columns (no created_at), events INSERT(origin_kind) + SELECT(origin_kind).
-- Existing receipt privileges unchanged. No UPDATE/DELETE/TRUNCATE dispatch,
-- origin UPDATE, ownership, trigger bypass, schema CREATE or GRANT OPTION.
-- legacy is unclassified history, NOT proof of received patient input.
-- Actual JOIN source is authenticated and domain-bound by enrollment code.
-- Outbound digest namespace is distinct; inbound parser never manufactures it.
-- Existing handoff foreign keys and reply ledger stay intact, not relaxed.
ROLLBACK;
