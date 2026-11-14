-- REVIEW ONLY. No approval, window, runtime grant or START. Default rollback.
BEGIN;
SET LOCAL lock_timeout='1s';
SET LOCAL statement_timeout='10s';
DO $guard$
BEGIN
 IF current_database()<>'nexus_whatsapp_inbox_teste' OR current_user<>'nexus_inbox_teste'
 OR session_user<>current_user OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR NOT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false) THEN
  RAISE EXCEPTION 'Exact private test target required';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_class WHERE oid='nexus_pilot_refresh_v1.private_approvals'::regclass AND relowner=current_user::regrole) THEN
  RAISE EXCEPTION 'Private table ownership required';
 END IF;
END;
$guard$;
LOCK TABLE nexus_pilot_refresh_v1.private_approvals IN ACCESS EXCLUSIVE MODE NOWAIT;
DO $change$
DECLARE previous_name name;
BEGIN
 IF EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals) THEN
  RAISE EXCEPTION 'Existing approval requires independent reconciliation';
 END IF;
 SELECT conname INTO STRICT previous_name FROM pg_constraint
 WHERE conrelid='nexus_pilot_refresh_v1.private_approvals'::regclass AND contype='c'
 AND pg_get_constraintdef(oid)='CHECK ((run_closes_at = (run_opens_at + ''02:00:00''::interval)))';
 EXECUTE format('ALTER TABLE nexus_pilot_refresh_v1.private_approvals DROP CONSTRAINT %I',previous_name);
 ALTER TABLE nexus_pilot_refresh_v1.private_approvals ADD CONSTRAINT approved_finite_run_duration
 CHECK (run_closes_at-run_opens_at IN (INTERVAL '5 minutes',INTERVAL '2 hours'));
END;
$change$;
ROLLBACK;
