-- REVIEW ONLY; new local-reviewed hardening, NOT an unchanged LIVE migration.
-- Purpose: PostgreSQL SELECT FOR SHARE requires some UPDATE privilege.
-- Existing configure/revise window paths preserve created_at. Never grant UPDATE on timing fields.
-- Prerequisites: public window table has reviewed shape; runtime is non-owner and cannot disable triggers.
-- Apply this trigger and column grant ATOMICALLY, only after explicit review/authorization.
BEGIN;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='20s';
CREATE FUNCTION public.nexus_family_window_created_at_immutable_v1() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
  IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
    RAISE EXCEPTION 'Test window creation timestamp is immutable';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER family_window_created_at_immutable_v1
BEFORE UPDATE ON public.nexus_family_pilot_window
FOR EACH ROW EXECUTE FUNCTION public.nexus_family_window_created_at_immutable_v1();
REVOKE ALL ON FUNCTION public.nexus_family_window_created_at_immutable_v1() FROM PUBLIC;
-- Trigger invocation does not need runtime EXECUTE; no callable privileged helper.
GRANT UPDATE(created_at) ON public.nexus_family_pilot_window TO nexus_pilot_runtime_v1;
-- No privilege on opens_at/closes_at/duration_seconds/active_run_id/clinic_id; no INSERT/DELETE/TRUNCATE.
ROLLBACK;
