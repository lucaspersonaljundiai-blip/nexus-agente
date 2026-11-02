-- REVIEW ONLY: execute nowhere without independent schema/ACL/key approval.
-- No secrets, grants or runtime activation are performed by this proposal.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='30s';
CREATE TABLE nexus_family_waitlist_recipients (
 clinic_id TEXT NOT NULL, run_id TEXT NOT NULL,
 contact_digest TEXT NOT NULL CHECK(contact_digest~'^[0-9a-f]{64}$'),
 recipient_ref TEXT NOT NULL CHECK(recipient_ref~'^[0-9a-f]{64}$'),
 source_event TEXT NOT NULL, source_time TIMESTAMPTZ NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL CHECK(expires_at>source_time AND expires_at<=source_time+interval '24 hours'),
 session_sha TEXT NOT NULL CHECK(session_sha~'^[0-9a-f]{64}$'),
 key_id TEXT NOT NULL CHECK(length(key_id) BETWEEN 1 AND 128),
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL CHECK(octet_length(ciphertext) BETWEEN 16 AND 4096),
 PRIMARY KEY(clinic_id,run_id,contact_digest), UNIQUE(recipient_ref),
 FOREIGN KEY(clinic_id,run_id,contact_digest) REFERENCES nexus_family_waitlist_entries(clinic_id,run_id,contact_digest),
 FOREIGN KEY(clinic_id,source_event,contact_digest) REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
);
CREATE INDEX nexus_waitlist_recipients_expiry ON nexus_family_waitlist_recipients(expires_at);
-- Proposed runtime access: SELECT/INSERT only, no UPDATE/DELETE/TRUNCATE.
-- Separate approved retention custodian deletes expired/withdrawn envelopes;
-- never grant that role automatic sending rights. Expiry ALWAYS denies reads
-- through resolve regardless of whether cleanup has physically run.
-- Direct DB administrators remain inside the trusted computing base.
ALTER TABLE nexus_family_waitlist_recipients ENABLE ROW LEVEL SECURITY;
CREATE POLICY waitlist_recipient_scope ON nexus_family_waitlist_recipients TO nexus_pilot_runtime_v1
 USING(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run') WITH CHECK(clinic_id=:'pilot_clinic' AND run_id=:'pilot_run');
-- Separate custodian primitive: SECURITY INVOKER, no runtime execute/delete grant.
-- Activation requires approved custodian + schedule; expiry alone is not erasure.
CREATE FUNCTION nexus_waitlist_purge_recipients_v1(p_clinic TEXT,p_run TEXT)
 RETURNS BIGINT LANGUAGE plpgsql SECURITY INVOKER SET search_path=public,pg_catalog AS $$
DECLARE removed BIGINT;
BEGIN
 DELETE FROM nexus_family_waitlist_recipients r WHERE r.clinic_id=p_clinic AND r.run_id=p_run
 AND (r.expires_at<=clock_timestamp() OR EXISTS(
   SELECT 1 FROM nexus_family_waitlist_entries e JOIN nexus_family_pilot_contacts c
    ON c.clinic_id=e.clinic_id AND c.contact_digest=e.contact_digest
   WHERE e.clinic_id=r.clinic_id AND e.run_id=r.run_id AND e.contact_digest=r.contact_digest
     AND (e.state='left' OR c.consent_confirmed=FALSE)));
 GET DIAGNOSTICS removed=ROW_COUNT;
 RETURN removed;
END; $$;
REVOKE ALL ON FUNCTION nexus_waitlist_purge_recipients_v1(TEXT,TEXT) FROM PUBLIC;
ROLLBACK;
