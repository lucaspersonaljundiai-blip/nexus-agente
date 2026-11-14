"""Internal registration stage; no phone persistence, consent, sends or COMMIT.

Caller must verify private owner/target, supply a user-authorized phone and
Meta's existing backend digest key; never print these inputs or their digest.
"""
import hashlib,hmac,re

def stage(cur,*,phone,key,clinic='nexus-piloto'):
    if type(phone) is not str or not re.fullmatch('55[0-9]{10,11}',phone):raise ValueError('Invalid test phone')
    if type(key) is not bytes or len(key)<32 or clinic!='nexus-piloto':raise ValueError('Fixed test configuration required')
    digest=hmac.new(key,'\0'.join(('family_contact',clinic,phone)).encode(),hashlib.sha256).hexdigest()
    cur.execute('SHOW transaction_isolation')
    if cur.fetchone()!=('read committed',):raise PermissionError()
    cur.execute('LOCK TABLE public.nexus_family_pilot_contacts IN SHARE ROW EXCLUSIVE MODE NOWAIT')
    cur.execute('SELECT role,contact_digest,consent_confirmed FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s',(clinic,))
    rows=cur.fetchall()
    if rows:
        if len(rows)==1 and rows[0][:2]==('PAI',digest):return {'status':'ALREADY_REGISTERED_NO_CHANGE','consent_confirmed':rows[0][2] is True}
        raise PermissionError('Existing roster requires reconciliation')
    cur.execute('INSERT INTO public.nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES(%s,%s,%s,false)',(clinic,'PAI',digest))
    if cur.rowcount!=1:raise PermissionError('Registration not confirmed')
    return {'status':'SINGLE_TEST_CONTACT_STAGED','consent_confirmed':False}


def verify(cur,*,phone,key,clinic,consent):
    digest=hmac.new(key,'\0'.join(('family_contact',clinic,phone)).encode(),hashlib.sha256).hexdigest()
    cur.execute('SELECT role,contact_digest,consent_confirmed FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s',(clinic,))
    if cur.fetchall()!=[('PAI',digest,consent)]:raise PermissionError('Registration postimage mismatch')
