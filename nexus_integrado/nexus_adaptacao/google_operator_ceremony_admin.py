"""Private terminal ceremony operations; NEVER import into the public runtime.

No authentication server, migrations, roles or automatic grants. The caller must
already be operating an explicitly authorized, authenticated private terminal
with a separately restricted administrative database connection. A confirmation
string is an accident guard, not proof of authority. The interactive CLI remains
terminal-only. The separately authorized private Render job may invoke authorize()
for one explicitly supplied browser. Review and approval remain terminal-only.
"""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from .google_operator_ceremony import pairing_context
from .google_operator_identification import SupervisorChallenge, VerifiedIdentityCandidate, _challenge
from .google_operator_identification_pg import PostgresOperatorIdentificationStore
from .google_operator_candidate_approval_pg import PrivateCandidateApprovalStore
from .google_operator_login import SupervisedFirstAdmin, _aware
from .google_operator_login_pg import OperatorStorageRejected, _date

AUTHORIZE='AUTHORIZE_THIS_BROWSER_FOR_IDENTIFICATION'
REVIEW='REVIEW_VERIFIED_IDENTITY_PRIVATELY'
APPROVE='APPROVE_THIS_SUBJECT_AS_ADMIN_AND_ALLOW_CALENDAR_LINK'

PREPARATION_SECONDS = 2 * 60 * 60
READY = 'READY_FOR_FIVE_MINUTE_IDENTIFICATION'

def wait_for_preparation(*, read, monotonic, utcnow):
    """Inert readiness gate, not authority. No database, secrets, grants or retries.

    Both elapsed and wall clocks are checked to fail closed across suspension,
    backward wall-clock movement or a stalled prompt. Cancellation does no I/O.
    """
    started = monotonic()
    wall = utcnow()
    if not _aware(wall):
        raise ValueError('Preparation unavailable')
    answer = read('When the SAME browser and private operator are ready, type '+READY+': ')
    elapsed = monotonic() - started
    final = utcnow()
    if (not _aware(final) or answer != READY
            or not 0 <= elapsed < PREPARATION_SECONDS
            or not 0 <= (final-wall).total_seconds() < PREPARATION_SECONDS):
        raise ValueError('Preparation expired or cancelled')
    return started, wall

def preparation_still_valid(window, *, monotonic, utcnow):
    started, wall = window
    final = utcnow()
    if (not _aware(final) or not 0 <= monotonic()-started < PREPARATION_SECONDS
            or not 0 <= (final-wall).total_seconds() < PREPARATION_SECONDS):
        raise ValueError('Preparation expired before authorization')

class PrivateCeremonyOperator:
    def __init__(self, *, administrative_store, clock=lambda:datetime.now(timezone.utc)):
        if type(administrative_store) is not PostgresOperatorIdentificationStore or not callable(clock):
            raise ValueError('Private administrative dependencies required')
        self._store,self._clock=administrative_store,clock
        self._approval=PrivateCandidateApprovalStore(administrative_store=administrative_store,clock=clock)
    def __repr__(self):return 'PrivateCeremonyOperator(<private dependencies>)'
    def _context(self,pair_id):return pairing_context(self._store._storage._index_key,pair_id)
    def authorize(self, pair_id, *, confirmation):
        """Insert a one-use five-minute ceremony; no overwrite, principal or login."""
        try:
            if confirmation!=AUTHORIZE:raise ValueError()
            _,challenge,browser,reference,_=self._context(pair_id)
            storage=self._store._storage;now=self._clock()
            if not _aware(now):raise ValueError()
            supervisor=storage._index('identification-supervisor',[reference])
            with storage._tx() as cur:
                self._approval._require_read_committed(cur)
                current=storage._now(cur,now)
                record=SupervisorChallenge(reference,challenge,browser,current,current+timedelta(seconds=300))
                envelope=storage._seal('identification-supervisor',challenge,asdict(record))
                cur.execute('INSERT INTO nexus_identification_v1.supervisors (supervisor_hash,active) VALUES (%s,TRUE)',(supervisor,))
                cur.execute('INSERT INTO nexus_identification_v1.challenges '
                    '(challenge_hash,supervisor_hash,browser_hash,expires_at,key_id,nonce,ciphertext) '
                    'VALUES (%s,%s,%s,%s,%s,%s,%s)',(challenge,supervisor,browser,record.expires_at,*envelope))
                fresh=storage._now(cur,current,record.expires_at)
            final=self._clock()
            if not _aware(final) or not fresh<=final<record.expires_at:raise ValueError()
            return record
        except Exception:
            raise OperatorStorageRejected('Private ceremony unavailable; reconcile uncertain writes') from None
    def _review(self,pair_id):
        _,challenge,browser,reference,_=self._context(pair_id)
        storage=self._store._storage;now=self._clock()
        if not _aware(now):raise ValueError()
        with storage._tx() as cur:
            self._approval._require_read_committed(cur)
            row,supervision=self._store._locked_challenge(cur,challenge,browser)
            current=storage._now(cur,now,supervision.expires_at)
            _challenge(supervision,challenge,browser,current)
            if (row[2] is not False or row[3] is None or row[7] is not True
                    or supervision.reference!=reference):raise ValueError()
            cur.execute('SELECT supervisor_hash,verified_at,expires_at,key_id,nonce,ciphertext '
                'FROM nexus_identification_v1.candidates WHERE challenge_hash=%s',(challenge,))
            candidate=cur.fetchone()
            if candidate is None or bytes(candidate[0])!=bytes(row[8]):raise ValueError()
            data=storage._open('identification-candidate',challenge,candidate[3:])
            if type(data) is not dict or set(data)!=set(VerifiedIdentityCandidate.__dataclass_fields__):raise ValueError()
            verified,expires=_date(data['verified_at']),_date(data['expires_at'])
            if (data['supervision_reference']!=reference or data['challenge_digest']!=challenge.hex()
                    or data['issuer'] not in ('accounts.google.com','https://accounts.google.com')
                    or type(data['subject']) is not str or not 1<=len(data['subject'])<=255
                    or any(ord(c)<33 or ord(c)>126 for c in data['subject'])
                    or data['operator_authenticated'] is not False or data['administrator_authorized'] is not False
                    or verified!=candidate[1] or expires!=candidate[2]
                    or not supervision.created_at<=verified<=current<expires<=supervision.expires_at
                    or (expires-verified).total_seconds()>300):raise ValueError()
            fresh=storage._now(cur,current,expires)
        final=self._clock()
        if not _aware(final) or not fresh<=final<expires:raise ValueError()
        return VerifiedIdentityCandidate(reference,challenge,data['issuer'],data['subject'],verified,expires)
    def review(self,pair_id,*,confirmation):
        """Return verified identity to the private supervisor, never public HTTP/logs."""
        try:
            if confirmation!=REVIEW:raise ValueError()
            return self._review(pair_id)
        except Exception:
            raise OperatorStorageRejected('Private identity review unavailable') from None
    def approve(self,pair_id,*,expected_subject,operator_id,clinic_id,calendar_id,confirmation):
        """Human selects exact subject/context. Promotion independently rechecks DB."""
        try:
            if confirmation!=APPROVE:raise ValueError()
            candidate=self._review(pair_id)
            if expected_subject!=candidate.subject:raise ValueError()
            _,challenge,browser,reference,approval_id=self._context(pair_id)
            approved=SupervisedFirstAdmin(approval_id,expected_subject,operator_id,clinic_id,calendar_id,candidate.expires_at)
            return self._approval.promote(challenge_digest=challenge,browser_digest=browser,
                supervisor_reference=reference,approval=approved)
        except Exception:
            raise OperatorStorageRejected('Private approval unavailable; reconcile uncertain writes') from None


def main(argv=None):
    """Interactive private shell ONLY. DSN is transient getpass input, never argv/env."""
    import argparse,base64,getpass,os,sys
    parser=argparse.ArgumentParser(description='Private supervised ceremony; never public/server startup')
    parser.add_argument('action',choices=('authorize','review','approve'))
    parser.add_argument('--prepare', action='store_true', help='Inert readiness wait up to two hours, authorize only; never extends approval')
    args=parser.parse_args(argv)
    if args.prepare and args.action!='authorize':
        parser.error('--prepare is available only for authorize')
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print('Authenticated interactive private terminal required',file=sys.stderr);return 2
    try:
        preparation=None
        if args.prepare:
            import time
            print('Preparation only: no authorization yet and no browser pairing retained. '
                  'After readiness, create a NEW pairing in the intended browser and copy its identifier. '
                  'The five-minute identification window starts only after private authorization.')
            preparation=wait_for_preparation(read=input,monotonic=time.monotonic,
                                 utcnow=lambda:datetime.now(timezone.utc))
            print('Now open /operator/enroll and use New pairing. Copy the NEW identifier, not an earlier one.')
        pair_id=input('Public pairing identifier from the intended browser: ').strip()
        required={'authorize':AUTHORIZE,'review':REVIEW,'approve':APPROVE}[args.action]
        context={}
        if args.action=='approve':
            for name in ('expected_subject','operator_id','clinic_id','calendar_id'):
                context[name]=input(name+' (explicit reviewed value): ')
            print('This approves the exact entered subject/context as administrator and permits Calendar linking; it does not grant Google consent.')
        confirmation=input('Type exactly '+required+': ')
        if confirmation!=required:raise ValueError()
        key=base64.b64decode(os.environ['NEXUS_GOOGLE_ENCRYPTION_KEY_B64'],validate=True)
        index=base64.b64decode(os.environ['NEXUS_GOOGLE_INDEX_KEY_B64'],validate=True)
        if len(key)!=32 or len(index)!=32 or key==index:raise ValueError()
        pairing_context(index,pair_id)
        dsn=getpass.getpass('Authorized restricted ADMIN PostgreSQL DSN (hidden, not retained): ')
        if not dsn.startswith(('postgres://','postgresql://')):raise ValueError()
        from .google_oauth_pg_storage import EnvelopeCipher
        class KeyProvider:
            def active(self):return 'render-v1',key
            def get(self,key_id):
                if key_id!='render-v1':raise ValueError()
                return key
        import psycopg
        def connect():
            return psycopg.connect(dsn,sslmode='require',connect_timeout=5,autocommit=False,
                options='-c statement_timeout=5000 -c lock_timeout=2000')
        if preparation is not None:
            preparation_still_valid(preparation,monotonic=time.monotonic,
                                    utcnow=lambda:datetime.now(timezone.utc))
        operator=PrivateCeremonyOperator(administrative_store=PostgresOperatorIdentificationStore(
            connect,EnvelopeCipher(KeyProvider()),index_key=index))
        if args.action=='review':
            identity=operator.review(pair_id,confirmation=confirmation)
            print('Verified Google subject (private review only): '+identity.subject)
            print('This candidate is NOT an administrator or authenticated operator.')
        else:
            getattr(operator,args.action)(pair_id,confirmation=confirmation,**context)
            print('Private operation acknowledged. No Calendar consent was granted.')
        return 0
    except Exception:
        print('Private operation unavailable. Do not retry uncertain writes; reconcile privately.',file=sys.stderr)
        return 1

if __name__=='__main__':raise SystemExit(main())
