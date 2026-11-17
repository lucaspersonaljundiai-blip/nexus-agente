-- Explicit private owner migration. Never run on import, startup or webhook.
-- No legacy schema/role access. A duplicate table is an error, not a retry.
BEGIN;
LOCK TABLE nexus_v6_test.runs IN SHARE ROW EXCLUSIVE MODE;
DO $$ BEGIN
 IF current_database()<>'nexus_whatsapp_inbox_teste' OR current_user<>'nexus_inbox_teste' OR session_user<>current_user
 THEN RAISE EXCEPTION 'Private V6 owner required'; END IF;
 IF EXISTS(SELECT 1 FROM nexus_v6_test.runs WHERE fence_state<>'CLOSED')
 THEN RAISE EXCEPTION 'Close or reconcile V6 before migration'; END IF;
END $$;
CREATE TABLE nexus_v6_test.media_attempts (
 run_id TEXT NOT NULL REFERENCES nexus_v6_test.runs(run_id),
 clinic_id TEXT NOT NULL, sender_digest TEXT NOT NULL CHECK(sender_digest ~ '^[0-9a-f]{64}$'),
 offer_ref TEXT NOT NULL,
 asset_kind TEXT NOT NULL CHECK(asset_kind IN ('IMAGE','AUDIO')),
 phase TEXT NOT NULL CHECK(phase IN ('UPLOAD','SEND')),
 asset_sha256 TEXT NOT NULL CHECK(asset_sha256 ~ '^[0-9a-f]{64}$'),
 state TEXT NOT NULL CHECK(state IN ('ATTEMPTED','ACCEPTED','REJECTED','UNKNOWN')),
 media_id TEXT, provider_digest TEXT CHECK(provider_digest ~ '^[0-9a-f]{64}$'),
 attempted_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 completed_at TIMESTAMPTZ,
 PRIMARY KEY(run_id,offer_ref,asset_kind,phase),
 FOREIGN KEY(run_id,offer_ref) REFERENCES nexus_v6_test.offers(run_id,offer_ref),
 CHECK((asset_kind='IMAGE' AND asset_sha256='b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1')
    OR (asset_kind='AUDIO' AND asset_sha256='03ece5c6fc158abd2a23d14d5eff83fc654a8880ee6486f6a1facea0c7032bcd')),
 CHECK((state='ACCEPTED' AND phase='UPLOAD' AND media_id IS NOT NULL AND media_id ~ '^[0-9]{5,40}$' AND provider_digest IS NULL)
    OR (state='ACCEPTED' AND phase='SEND' AND media_id IS NULL AND provider_digest IS NOT NULL)
    OR (state<>'ACCEPTED' AND media_id IS NULL AND provider_digest IS NULL)),
 CHECK((state='ATTEMPTED' AND completed_at IS NULL) OR (state<>'ATTEMPTED' AND completed_at IS NOT NULL))
);
REVOKE ALL ON nexus_v6_test.media_attempts FROM PUBLIC;
GRANT SELECT,INSERT,UPDATE ON nexus_v6_test.media_attempts TO nexus_v6_runtime;
COMMIT;
