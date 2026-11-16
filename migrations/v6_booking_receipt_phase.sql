-- Reviewed incremental TEST-only upgrade; NEVER replay first schema installer.
BEGIN;
DO $$
DECLARE prior_definition TEXT;
BEGIN
  IF current_database() <> 'nexus_whatsapp_inbox_teste'
     OR current_user <> 'nexus_inbox_teste'
     OR session_user <> 'nexus_inbox_teste' THEN
    RAISE EXCEPTION 'V6_RECEIPT_UPGRADE_DENIED';
  END IF;
  -- Offline upgrade only, no running or unresolved pilot may be modified.
  LOCK TABLE nexus_v6_test.runs IN ACCESS EXCLUSIVE MODE;
  IF EXISTS (SELECT 1 FROM nexus_v6_test.runs
             WHERE fence_state IN ('READY','RUNNING','HOLD')) THEN
    RAISE EXCEPTION 'V6_RECEIPT_UPGRADE_DENIED';
  END IF;
  SELECT pg_get_constraintdef(oid) INTO prior_definition
    FROM pg_constraint
    WHERE conrelid='nexus_v6_test.outbound_attempts'::regclass
      AND conname='outbound_attempts_menu_kind_check' AND contype='c'
      AND conkey=ARRAY[(SELECT attnum FROM pg_attribute
          WHERE attrelid='nexus_v6_test.outbound_attempts'::regclass
            AND attname='menu_kind' AND NOT attisdropped)]::smallint[];
  IF prior_definition IS DISTINCT FROM
    'CHECK ((menu_kind = ANY (ARRAY[''SLOT''::text, ''CONFIRM''::text])))' THEN
    RAISE EXCEPTION 'V6_RECEIPT_UPGRADE_DENIED';
  END IF;
END $$;
ALTER TABLE nexus_v6_test.outbound_attempts
  DROP CONSTRAINT outbound_attempts_menu_kind_check;
ALTER TABLE nexus_v6_test.outbound_attempts
  ADD CONSTRAINT outbound_attempts_menu_kind_check
  CHECK (menu_kind IN ('SLOT','CONFIRM','RECEIPT'));
-- Existing UNIQUE(run_id,offer_ref,menu_kind) keeps final sends one-attempt.
-- No new table, broad grants, V5 mutation or provider I/O.
COMMIT;
