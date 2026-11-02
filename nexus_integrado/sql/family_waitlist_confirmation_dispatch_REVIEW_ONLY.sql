-- LOCAL REVIEW ONLY. No new sender permission or patient destination store.
-- Explicit private_owner/clinic/run approval and isolated PG validation required.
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
CREATE TABLE nexus_family_waitlist_confirmation_dispatch (
 clinic_id TEXT NOT NULL,run_id TEXT NOT NULL,operation_id TEXT NOT NULL,selection_event TEXT NOT NULL,
 contact_digest TEXT NOT NULL,source_time TIMESTAMPTZ NOT NULL,
 payload_sha TEXT NOT NULL CHECK(payload_sha~'^[0-9a-f]{64}$'),expires_at TIMESTAMPTZ NOT NULL,
 generation BIGINT NOT NULL CHECK(generation>=1),created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(clinic_id,selection_event),UNIQUE(clinic_id,operation_id),
 CHECK(source_time<=created_at AND created_at<expires_at AND expires_at<=source_time+interval '300 seconds'),
 FOREIGN KEY(clinic_id,operation_id) REFERENCES nexus_family_waitlist_handoffs(clinic_id,operation_id),
 FOREIGN KEY(clinic_id,selection_event) REFERENCES nexus_family_waitlist_handoffs(clinic_id,selection_event),
 FOREIGN KEY(clinic_id,selection_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 FOREIGN KEY(clinic_id,run_id) REFERENCES nexus_family_pilot_window_history(clinic_id,run_id)
);
CREATE FUNCTION nexus_waitlist_dispatch_immutable_v1() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Confirmation source history is immutable'; END IF;
 IF NOT EXISTS(SELECT 1 FROM nexus_family_waitlist_handoffs h WHERE h.clinic_id=NEW.clinic_id
    AND h.operation_id=NEW.operation_id AND h.selection_event=NEW.selection_event
    AND h.run_id=NEW.run_id AND h.contact_digest=NEW.contact_digest AND h.state='selected'
    AND NEW.expires_at<=h.expires_at) THEN RAISE EXCEPTION 'Exact selected handoff required'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER waitlist_dispatch_immutable BEFORE INSERT OR UPDATE OR DELETE ON nexus_family_waitlist_confirmation_dispatch
 FOR EACH ROW EXECUTE FUNCTION nexus_waitlist_dispatch_immutable_v1();
CREATE TRIGGER waitlist_dispatch_no_truncate BEFORE TRUNCATE ON nexus_family_waitlist_confirmation_dispatch
 FOR EACH STATEMENT EXECUTE FUNCTION nexus_waitlist_dispatch_immutable_v1();
REVOKE ALL ON FUNCTION nexus_waitlist_dispatch_immutable_v1() FROM PUBLIC;
ALTER TABLE nexus_family_waitlist_confirmation_dispatch ENABLE ROW LEVEL SECURITY;
CREATE POLICY waitlist_confirmation_dispatch_scope ON nexus_family_waitlist_confirmation_dispatch TO nexus_pilot_runtime_v1
 USING(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run') WITH CHECK(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run');
-- ACL PROPOSAL ONLY: SELECT plus INSERT(clinic_id,run_id,operation_id,selection_event,
-- contact_digest,source_time,payload_sha,expires_at,generation). NO UPDATE/DELETE/
-- TRUNCATE/owner/trigger/GRANT OPTION; append-only row reads need no FOR SHARE.
-- Original event is INSERTed once with queued payload in the same selection
-- transaction; no new UPDATE(reply_payload) grant and no new receipt privileges.
ROLLBACK;
