-- LOCAL REVIEW ONLY: prerequisite for NXW1 interest audit, not a feature gate.
-- PostgreSQL 16 canonical CHECK13 preimage. Supply approved private_owner.
-- Run only with separately approved quiescence/target/backup/activation plan.
-- Historical family_calendar_audit_outcomes_v1.sql is NOT edited or replayed.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='30s';
SET LOCAL search_path=pg_catalog,public;
LOCK TABLE public.nexus_family_pilot_audit IN ACCESS EXCLUSIVE MODE;
SELECT current_user=:'private_owner'
 AND current_user<>'nexus_pilot_runtime_v1'
 AND current_user=session_user
 AND EXISTS (
  SELECT 1 FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
  WHERE n.nspname='public' AND t.relname='nexus_family_pilot_audit'
   AND t.relkind='r' AND t.relowner=(SELECT oid FROM pg_roles WHERE rolname=:'private_owner')
 )
 AND (SELECT count(*)=1 FROM pg_constraint c
  JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attname='outcome' AND NOT a.attisdropped
  WHERE c.conrelid='public.nexus_family_pilot_audit'::regclass
   AND c.conname='nexus_family_pilot_audit_outcome_check'
   AND c.contype='c' AND c.convalidated AND NOT c.connoinherit
   AND c.conkey=ARRAY[a.attnum]::smallint[]
   AND a.atttypid='text'::regtype AND a.attnotnull
   AND pg_get_constraintdef(c.oid,false)=$expected$CHECK ((outcome = ANY (ARRAY['before_open'::text, 'after_close'::text, 'waiting_consent'::text, 'consented'::text, 'opted_out'::text, 'prompt'::text, 'confirmed'::text, 'slot_conflict'::text, 'doctor_view'::text, 'delivery_status'::text, 'calendar_unavailable'::text, 'calendar_pending'::text, 'calendar_prompt'::text])))$expected$
 ) AS audit_preimage_ok \gset
\if :audit_preimage_ok
\else
ROLLBACK;
SELECT 1/0;
\endif
ALTER TABLE public.nexus_family_pilot_audit
 DROP CONSTRAINT nexus_family_pilot_audit_outcome_check;
ALTER TABLE public.nexus_family_pilot_audit
 ADD CONSTRAINT nexus_family_pilot_audit_outcome_check CHECK (outcome IN (
 'before_open',
 'after_close',
 'waiting_consent',
 'consented',
 'opted_out',
 'prompt',
 'confirmed',
 'slot_conflict',
 'doctor_view',
 'delivery_status',
 'calendar_unavailable',
 'calendar_pending',
 'calendar_prompt',
 'waitlist_interest'
 ));
-- No rows, columns, NOT NULL, grants, policies, triggers or history are modified.
-- ADD CHECK validates every existing row; any failure aborts the transaction.
-- Deliberate review default. Applying COMMIT requires separate approval.
ROLLBACK;
