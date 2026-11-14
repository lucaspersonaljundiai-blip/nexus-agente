"""Fixed catalog projection for structural comparison; no application rows."""
import hashlib
import json

RELATIONS = (
    'public.nexus_family_pilot_events',
    'public.nexus_family_pilot_bookings',
    'public.nexus_family_calendar_writes',
    'public.trinity_test_booking_claim',
    'morpheus_changes_v1.bookings',
    'morpheus_changes_v1.operations',
    'morpheus_changes_v1.applied_events',
    'nexus_google_write_policy_v1.policies',
    'public.nexus_family_cancel_confirmations',
)

CATALOG_SQL = """SELECT COALESCE(jsonb_object_agg(r.name,
 CASE WHEN c.oid IS NULL THEN 'null'::jsonb ELSE jsonb_build_object(
 'columns',COALESCE((SELECT jsonb_agg(jsonb_build_object(
   'name',a.attname,'type',pg_catalog.format_type(a.atttypid,a.atttypmod),
   'notnull',a.attnotnull,'default',pg_catalog.pg_get_expr(d.adbin,d.adrelid)) ORDER BY a.attname)
   FROM pg_catalog.pg_attribute a LEFT JOIN pg_catalog.pg_attrdef d
   ON d.adrelid=a.attrelid AND d.adnum=a.attnum
   WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped),'[]'::jsonb),
 'constraints',COALESCE((SELECT jsonb_agg(jsonb_build_object(
   'name',k.conname,'type',k.contype,'deferrable',k.condeferrable,
   'deferred',k.condeferred,'validated',k.convalidated,
   'definition',pg_catalog.pg_get_constraintdef(k.oid)) ORDER BY k.conname)
   FROM pg_catalog.pg_constraint k WHERE k.conrelid=c.oid),'[]'::jsonb),
 'triggers',COALESCE((SELECT jsonb_agg(jsonb_build_object(
   'name',t.tgname,'enabled',t.tgenabled,
   'definition',pg_catalog.pg_get_triggerdef(t.oid),
   'function_md5',pg_catalog.md5(pg_catalog.pg_get_functiondef(t.tgfoid))) ORDER BY t.tgname)
   FROM pg_catalog.pg_trigger t WHERE t.tgrelid=c.oid AND NOT t.tgisinternal),'[]'::jsonb)
 ) END),'{}'::jsonb)
 FROM (VALUES """ + ','.join("('"+name+"')" for name in RELATIONS) + """ ) r(name)
 LEFT JOIN pg_catalog.pg_class c ON c.oid=pg_catalog.to_regclass(r.name)
 AND c.relkind IN ('r','p')"""


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
