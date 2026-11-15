"""Narrow owner/patient overlap for the explicit existing TEST solo service.

This does not enroll a contact or authorize a reply. The caller must still
verify the consenting PAI and durable fresh reply claim before any send.
"""
import hmac


def permits_owner_patient(env,*,clinic_id,sender):
    try:
        if env.get('NEXUS_CURRENT_TEST_SOLO_OWNER_PATIENT_ENABLED')!='1':return False
        from .current_test_supervisor_wsgi import prepared_environment
        prepared_environment(env)
        if clinic_id!='nexus-piloto' or env.get('NEXUS_META_TEST_PHONE_NUMBER_ID')!='1368227223044885':return False
        if env.get('NEXUS_FAMILY_SEND_ALLOWED_ROLE')!='PAI':return False
        target=env.get('NEXUS_SOLO_TEST_RECIPIENT');owner=env.get('NEXUS_META_ALLOWED_TEST_SENDER')
        return (type(sender) is str and type(target) is str and type(owner) is str and
            hmac.compare_digest(sender,target) and hmac.compare_digest(sender,owner))
    except Exception:return False
