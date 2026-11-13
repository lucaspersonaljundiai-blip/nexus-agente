-- REVIEW ONLY: CREATE runtime column ACL candidate, not executed remotely.
-- Apply only after effective privilege/ownership audit; additive GRANTs are not confinement.
-- Does NOT provision contacts, policy, service approval, scope or Google consent.
-- Existing READ/session ACL is a prerequisite, NOT regranted here.
BEGIN;
GRANT USAGE ON SCHEMA public,morpheus_changes_v1,nexus_google_write_policy_v1,nexus_google_write_oauth_v1,nexus_operator_pilot_scope_v1,nexus_approved_service_config_v1 TO nexus_pilot_runtime_v1;
GRANT SELECT (binding_hash,revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,paused,revoked,refresh_authorized,key_id,nonce,ciphertext) ON nexus_google_write_policy_v1.policies TO nexus_pilot_runtime_v1;
GRANT SELECT (binding_hash,credential_ref,enrollment_hash,key_id,nonce,ciphertext) ON nexus_google_write_oauth_v1.credentials TO nexus_pilot_runtime_v1;
GRANT SELECT (binding_hash) ON nexus_google_write_oauth_v1.credential_locks TO nexus_pilot_runtime_v1;
GRANT SELECT (binding_hash,revision,valid_until,enabled,revoked,key_id,nonce,ciphertext) ON nexus_operator_pilot_scope_v1.scopes TO nexus_pilot_runtime_v1;
GRANT SELECT (binding_hash,source_ref,revision,revoked_at,revocation_ref) ON nexus_approved_service_config_v1.heads TO nexus_pilot_runtime_v1;
GRANT SELECT (binding_hash,revision,config_digest,valid_from,valid_until,approved_at,supersedes_revision,key_id,nonce,ciphertext) ON nexus_approved_service_config_v1.revisions TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,role,contact_digest,consent_confirmed) ON public.nexus_family_pilot_contacts TO nexus_pilot_runtime_v1;
GRANT UPDATE (consent_confirmed) ON public.nexus_family_pilot_contacts TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,opens_at,closes_at) ON public.nexus_family_pilot_window TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,contact_digest,stage,motive,visit_kind,exams,exam_kind,selected_slot,offer_snapshot) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,contact_digest,stage) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1;
GRANT UPDATE (stage,motive,visit_kind,exams,exam_kind,selected_slot,offer_snapshot) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams,exam_kind,confirmation_event_digest,confirmation_offer_snapshot) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams,exam_kind,confirmation_event_digest,confirmation_offer_snapshot) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1;
-- Row-lock privilege only: immutable trigger MUST reject any distinct digest change; no timestamp UPDATE.
GRANT UPDATE (confirmation_event_digest) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1;
GRANT UPDATE (reply_text,delivery_state) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,event_digest,role,event_kind,outcome) ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,event_digest,provider_state) ON public.nexus_family_pilot_meta_statuses TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,provider_ref,event_digest) ON public.nexus_family_reply_refs TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,provider_ref,event_digest) ON public.nexus_family_reply_refs TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,provider_ref,provider_state) ON public.nexus_family_reply_receipts TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,provider_ref,provider_state) ON public.nexus_family_reply_receipts TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,revision,configuration_sha,configuration_json) ON public.nexus_family_calendar_configurations TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,revision,configuration_sha,configuration_json) ON public.nexus_family_calendar_configurations TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,evidence_id,configuration_sha,query_started_at,observed_at,snapshot_json) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,evidence_id,configuration_sha,query_started_at,observed_at,snapshot_json) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,contact_digest,offer_id,slot_id,selection_event_digest,selected_at) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,contact_digest,offer_id,slot_id,selection_event_digest,selected_at) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,source_event_digest,contact_digest,offer_id,evidence_id,selected_at,binding_fingerprint) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,source_event_digest,contact_digest,offer_id,evidence_id,selected_at,binding_fingerprint) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,operation_id,binding_json,state,revision,event_id,etag,attempted_at) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,operation_id,booking_id,slot_id,contact_digest,source_event_digest,binding_json,fingerprint,state,revision) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1;
GRANT UPDATE (state,revision,attempted_at,updated_at,event_id,etag) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,booking_id,schema_version,confirmation_json,confirmation_ref,professional_id,starts_at,ends_at,buffer_before_seconds,buffer_after_seconds,execution_id,execution_fence,policy_version,execution_expires_at,state,event_id,slot_key,occupancy_version,occupancy_revision,occupancy_state,buffer_policy_revision,buffer_policy_digest,occupancy_digest,occupancy_release_json) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,booking_id,schema_version,confirmation_json,confirmation_ref,professional_id,starts_at,ends_at,buffer_before_seconds,buffer_after_seconds,execution_id,execution_fence,policy_version,execution_expires_at,state,slot_key,occupancy_version,occupancy_revision,occupancy_state,buffer_policy_revision,buffer_policy_digest,occupancy_digest) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1;
GRANT UPDATE (state,event_id,updated_at) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic,booking,calendar,professional,unit,event,starts,ends,etag,active,pending,revision,occupancy_version,service_id,buffer_before_seconds,buffer_after_seconds,buffer_policy_revision,buffer_policy_digest,occupancy_digest,origin_claim_reference) ON morpheus_changes_v1.bookings TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic,operation_id,booking,calendar,professional,unit,operation,state,occupancy_version,source_booking_revision,source_occupancy_digest,occupancy_fingerprint,confirmation_reference,confirmation_digest,source_starts,source_ends,source_service_id,source_buffer_before_seconds,source_buffer_after_seconds,source_buffer_policy_revision,source_buffer_policy_digest,starts,ends,target_service_id,target_buffer_before_seconds,target_buffer_after_seconds,target_buffer_policy_revision,target_buffer_policy_digest,target_occupancy_digest) ON morpheus_changes_v1.operations TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic,operation_id,booking,revision,event,resulting_etag,source_booking_revision,source_occupancy_digest,result_occupancy_digest,occupancy_fingerprint) ON morpheus_changes_v1.applied_events TO nexus_pilot_runtime_v1;
-- NO Morpheus writes, occupation release, DELETE/TRUNCATE, sequences, schema CREATE, role changes or grant option.
-- NO contact registration/role changes, window edits, policy/scope/config mutation or refresh.
-- Require strict role to have NO inherited broader access.
ROLLBACK;
