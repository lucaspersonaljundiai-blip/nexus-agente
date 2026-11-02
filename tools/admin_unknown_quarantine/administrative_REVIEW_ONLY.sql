-- LOCAL proposal only. Same private owner; NO grants/runtime privilege changes.
-- Reconcile target catalog before any separately approved application.
BEGIN;
CREATE SCHEMA nexus_admin_recovery_v1;
REVOKE ALL ON SCHEMA nexus_admin_recovery_v1 FROM PUBLIC;
CREATE TABLE nexus_admin_recovery_v1.authorities (
 authority_id text PRIMARY KEY CHECK(authority_id ~ '^[0-9a-f]{64}$'),
 purpose text NOT NULL CHECK(purpose IN ('CLOSE_UNKNOWN_ONLY','SUCCEED_CLOSED_ONLY','ACTIVATE_SUCCESSOR_AND_START','RECOVER_AND_START_DISTINCT_CONTEXT','STOP_ONLY')),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
 approved_by text NOT NULL CHECK(length(approved_by)>0),
 valid_until timestamptz NOT NULL, revoked boolean NOT NULL DEFAULT false,
 group_id bytea CHECK(octet_length(group_id)=32), old_run text, new_run text,
 UNIQUE(authority_id,purpose),
 CHECK((payload->>'action'=purpose) IS TRUE),
 CHECK(purpose NOT IN ('RECOVER_AND_START_DISTINCT_CONTEXT','STOP_ONLY') OR
  (group_id IS NOT NULL AND old_run IS NOT NULL AND new_run IS NOT NULL AND new_run<>old_run))
);
CREATE UNIQUE INDEX control_scope_once ON nexus_admin_recovery_v1.authorities(group_id,old_run,new_run,purpose)
 WHERE purpose IN ('RECOVER_AND_START_DISTINCT_CONTEXT','STOP_ONLY');
CREATE TABLE nexus_admin_recovery_v1.attempts (
 authority_id text NOT NULL, purpose text NOT NULL, phase text NOT NULL,
 consumed_at timestamptz NOT NULL,
 group_id bytea CHECK(octet_length(group_id)=32), run_id text, generation bigint,
 authority_preimage_sha256 text, implementation_sha256 text,
 old_run text, old_generation bigint, new_run text, packet_sha256 text,
 ordinal integer CHECK(ordinal>=0), request_sha256 text,
 PRIMARY KEY(authority_id,phase), UNIQUE(authority_id,purpose,phase),
 FOREIGN KEY(authority_id,purpose) REFERENCES nexus_admin_recovery_v1.authorities(authority_id,purpose),
 CHECK((CASE purpose
  WHEN 'CLOSE_UNKNOWN_ONLY' THEN phase='close' AND group_id IS NOT NULL AND run_id IS NOT NULL AND generation>0
   AND authority_preimage_sha256 ~ '^[0-9a-f]{64}$' AND implementation_sha256 ~ '^[0-9a-f]{64}$'
  WHEN 'SUCCEED_CLOSED_ONLY' THEN phase='successor' AND group_id IS NOT NULL AND old_run IS NOT NULL AND old_generation>0
   AND new_run IS NOT NULL AND new_run<>old_run AND packet_sha256 ~ '^[0-9a-f]{64}$'
  WHEN 'ACTIVATE_SUCCESSOR_AND_START' THEN phase IN ('policy','start') AND group_id IS NOT NULL AND run_id IS NOT NULL
  WHEN 'RECOVER_AND_START_DISTINCT_CONTEXT' THEN phase IN ('close','materialize_successor','successor','materialize_activation','web_disable','web_run','web_refresh','web_cancel','web_reschedule','web_stage_deploy','activate_policies','worker_resume_readonly','worker_manifest','worker_command','worker_deploy','ready','web_cancel_activate','web_reschedule_activate','web_enable','web_active_deploy','start') AND ordinal IS NOT NULL AND request_sha256 ~ '^[0-9a-f]{64}$'
  WHEN 'STOP_ONLY' THEN phase IN ('emergency_worker_suspend','emergency_web_disable','emergency_web_deploy') AND ordinal IS NOT NULL AND request_sha256 ~ '^[0-9a-f]{64}$'
  ELSE false END) IS TRUE)
);
CREATE UNIQUE INDEX close_tuple_once ON nexus_admin_recovery_v1.attempts(group_id,run_id,generation) WHERE purpose='CLOSE_UNKNOWN_ONLY';
CREATE UNIQUE INDEX successor_old_once ON nexus_admin_recovery_v1.attempts(group_id,old_run,old_generation) WHERE purpose='SUCCEED_CLOSED_ONLY';
CREATE UNIQUE INDEX successor_new_once ON nexus_admin_recovery_v1.attempts(new_run) WHERE purpose='SUCCEED_CLOSED_ONLY';
CREATE UNIQUE INDEX activation_phase_once ON nexus_admin_recovery_v1.attempts(group_id,run_id,phase) WHERE purpose='ACTIVATE_SUCCESSOR_AND_START';
CREATE UNIQUE INDEX control_ordinal_once ON nexus_admin_recovery_v1.attempts(authority_id,ordinal) WHERE purpose IN ('RECOVER_AND_START_DISTINCT_CONTEXT','STOP_ONLY');
CREATE TABLE nexus_admin_recovery_v1.audit (
 authority_id text NOT NULL, purpose text NOT NULL, phase text NOT NULL,
 recorded_at timestamptz NOT NULL,
 group_id bytea CHECK(octet_length(group_id)=32), clinic_id text, run_id text, generation bigint,
 owner_nonce text, custodian_nonce text, historical_outcome text, operational boolean, evidence jsonb,
 closure_id text, closure_purpose text NOT NULL DEFAULT 'CLOSE_UNKNOWN_ONLY' CHECK(closure_purpose='CLOSE_UNKNOWN_ONLY'),
 closure_phase text NOT NULL DEFAULT 'close' CHECK(closure_phase='close'),
 successor_id text, successor_purpose text NOT NULL DEFAULT 'SUCCEED_CLOSED_ONLY' CHECK(successor_purpose='SUCCEED_CLOSED_ONLY'),
 successor_phase text NOT NULL DEFAULT 'successor' CHECK(successor_phase='successor'),
 before_fence jsonb, after_fence jsonb, packet_sha256 text, result jsonb,
 ordinal integer CHECK(ordinal>=0), payload_sha256 text,
 PRIMARY KEY(authority_id,phase), UNIQUE(authority_id,purpose,phase),
 FOREIGN KEY(authority_id,purpose,phase) REFERENCES nexus_admin_recovery_v1.attempts(authority_id,purpose,phase),
 FOREIGN KEY(closure_id,closure_purpose,closure_phase) REFERENCES nexus_admin_recovery_v1.audit(authority_id,purpose,phase),
 FOREIGN KEY(successor_id,successor_purpose,successor_phase) REFERENCES nexus_admin_recovery_v1.audit(authority_id,purpose,phase),
 FOREIGN KEY(clinic_id,run_id) REFERENCES public.nexus_family_pilot_window_history(clinic_id,run_id),
 CHECK((CASE purpose
  WHEN 'CLOSE_UNKNOWN_ONLY' THEN phase='close' AND group_id IS NOT NULL AND clinic_id IS NOT NULL AND run_id IS NOT NULL AND generation>0
   AND owner_nonce ~ '^[0-9a-f]{64}$' AND custodian_nonce ~ '^[0-9a-f]{64}$'
   AND historical_outcome='INDETERMINATE_NOT_REPLAYED' AND operational=false AND jsonb_typeof(evidence)='object'
  WHEN 'SUCCEED_CLOSED_ONLY' THEN phase='successor' AND closure_id IS NOT NULL
   AND before_fence->>'state'='CLOSED' AND (after_fence->>'generation')::bigint=(before_fence->>'generation')::bigint+1
   AND after_fence->>'run_id'<>before_fence->>'run_id' AND packet_sha256 ~ '^[0-9a-f]{64}$' AND jsonb_typeof(result)='object'
  WHEN 'ACTIVATE_SUCCESSOR_AND_START' THEN phase IN ('policy','start') AND successor_id IS NOT NULL AND jsonb_typeof(result)='object'
  WHEN 'RECOVER_AND_START_DISTINCT_CONTEXT' THEN ordinal IS NOT NULL AND payload_sha256 ~ '^[0-9a-f]{64}$'
  WHEN 'STOP_ONLY' THEN phase IN ('emergency_worker_suspend','emergency_web_disable','emergency_web_deploy') AND ordinal IS NOT NULL AND payload_sha256 ~ '^[0-9a-f]{64}$'
  ELSE false END) IS TRUE)
);
CREATE UNIQUE INDEX close_audit_tuple_once ON nexus_admin_recovery_v1.audit(group_id,run_id,generation) WHERE purpose='CLOSE_UNKNOWN_ONLY';
CREATE UNIQUE INDEX audit_control_ordinal_once ON nexus_admin_recovery_v1.audit(authority_id,ordinal) WHERE purpose IN ('RECOVER_AND_START_DISTINCT_CONTEXT','STOP_ONLY');
CREATE FUNCTION nexus_admin_recovery_v1.reject_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'append-only administrative receipt'; END $$;
CREATE TRIGGER attempts_no_rewrite BEFORE UPDATE OR DELETE ON nexus_admin_recovery_v1.attempts FOR EACH ROW EXECUTE FUNCTION nexus_admin_recovery_v1.reject_rewrite();
CREATE TRIGGER attempts_no_truncate BEFORE TRUNCATE ON nexus_admin_recovery_v1.attempts FOR EACH STATEMENT EXECUTE FUNCTION nexus_admin_recovery_v1.reject_rewrite();
CREATE TRIGGER audit_no_rewrite BEFORE UPDATE OR DELETE ON nexus_admin_recovery_v1.audit FOR EACH ROW EXECUTE FUNCTION nexus_admin_recovery_v1.reject_rewrite();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON nexus_admin_recovery_v1.audit FOR EACH STATEMENT EXECUTE FUNCTION nexus_admin_recovery_v1.reject_rewrite();
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_admin_recovery_v1 FROM PUBLIC;
-- Fail closed on inherited/default ACLs; do not alter unrelated existing roles.
DO $$
DECLARE target regclass;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1') THEN
  RAISE EXCEPTION 'existing runtime identity required';
 END IF;
 IF has_schema_privilege('nexus_pilot_runtime_v1','nexus_admin_recovery_v1','USAGE,CREATE') THEN
  RAISE EXCEPTION 'unexpected runtime schema privilege';
 END IF;
 FOREACH target IN ARRAY ARRAY['nexus_admin_recovery_v1.authorities'::regclass,'nexus_admin_recovery_v1.attempts'::regclass,'nexus_admin_recovery_v1.audit'::regclass] LOOP
  IF has_table_privilege('nexus_pilot_runtime_v1',target,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
    OR has_any_column_privilege('nexus_pilot_runtime_v1',target,'SELECT,INSERT,UPDATE,REFERENCES') THEN
   RAISE EXCEPTION 'unexpected runtime administrative privilege';
  END IF;
 END LOOP;
END $$;
ROLLBACK;
