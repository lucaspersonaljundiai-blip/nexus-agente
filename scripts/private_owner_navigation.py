"""Private finite owner presentation/intake executor. No Calendar or enrollment.

Only the existing free private maintenance service. Real owner approval must
precede preparation and temporary credential custody; flags are accident guards.
"""
from datetime import datetime,timezone
import base64
import secrets
import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from private_nia_audio_pilot import PrivateAudioPilot,OPERATOR_SCHEMA,bounded_private_io
from nexus_adaptacao import owner_navigation_pilot as pilot
from nexus_adaptacao import nia_audio as audio,nia_home_menu as home
from nexus_adaptacao import operator_whatsapp_send as operator


def report(**data):print('NIA_OWNER_NAVIGATION '+json.dumps(data,sort_keys=True),flush=True)


class PrivateOwnerNavigation(PrivateAudioPilot):
    def __init__(self,env):
        super().__init__(env)
        c=self.config
        self.store=pilot.OwnerNavigationStore(self.connect,clinic=c['clinic'],owner=c['recipient'],key=c['key'])

    def prepare_navigation(self,approval):
        pilot.require(approval==pilot.APPROVAL)
        c=self.config
        with self.connect() as con,con.cursor() as cur:
            self.target(cur)
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            cur.execute("SELECT event_key,event_timestamp FROM public.nexus_meta_sandbox_events "
                "WHERE clinic_id=%s AND kind='message' AND sender_digest=%s "
                "AND event_timestamp>extract(epoch FROM clock_timestamp()-interval '24 hours') "
                "AND received_at>extract(epoch FROM clock_timestamp()-interval '24 hours') "
                'ORDER BY received_at DESC LIMIT 1',
                (c['clinic'],operator._digest(c,'sender',c['clinic'],c['recipient'])))
            source=cur.fetchone();pilot.require(source is not None)
            for table in (pilot.RUNS,pilot.EVENTS,pilot.REFS):
                cur.execute('SELECT to_regclass(%s) IS NULL',(table,))
                absent=cur.fetchone()[0]
                if table==pilot.RUNS:install=absent
                else:pilot.require(absent is install)
            if install:cur.execute(pilot.DDL)
            for ddl in OPERATOR_SCHEMA:cur.execute(ddl)
            cur.execute('SELECT 1 FROM '+pilot.RUNS+' WHERE run_id=%s',(pilot.RUN,))
            pilot.require(cur.fetchone() is None)
            cur.execute('INSERT INTO '+pilot.RUNS+' (run_id,approval,clinic_id,recipient_digest,source_event,'
                "opens_at,closes_at,phase) VALUES(%s,%s,%s,%s,%s,%s,%s+interval '20 minutes','home')",
                (pilot.RUN,pilot.APPROVAL,c['clinic'],pilot.digest(c['key'],'owner-recipient',c['clinic'],c['recipient']),source[0],now,now))
            key=pilot.digest(c['key'],'owner-initial-event',pilot.RUN)
            fp=pilot.digest(c['key'],'owner-initial-fingerprint',pilot.RUN,source[0])
            cur.execute('INSERT INTO '+pilot.EVENTS+' (run_id,event_key,fingerprint,sequence,expected_phase,'
                "source_timestamp,reply_kind,reply_text,clip_number,state) VALUES(%s,%s,%s,0,'home',%s,'home',%s,1,'queued')",
                (pilot.RUN,key,fp,source[1],home.WELCOME))
        report(phase='finite_owner_run_committed',window_minutes=20,max_replies=25,google_called=False)

    def _scope_event(self,cur,key,sequence,*,state=None):
        row=self.store.scope(cur)
        pilot.require(row[8]==sequence)
        cur.execute('SELECT sequence,expected_phase,source_timestamp,reply_kind,reply_text,clip_number,state FROM '+pilot.EVENTS+
            ' WHERE run_id=%s AND event_key=%s',(pilot.RUN,key))
        event=cur.fetchone()
        pilot.require(event is not None and event[:2]==(sequence,row[7]))
        pilot.require(row[13].timestamp()-86400<event[2]<=row[13].timestamp()+60)
        if state is not None:pilot.require(event[6]==state)
        return row,event

    def _retain(self,key,channel,request_id,provider_id):
        aad=(pilot.RUN+'\0'+key+'\0'+channel).encode()
        envelope=self.cipher.seal('owner-navigation-provider-v1',aad,
            json.dumps(dict(request_id=request_id,provider_id=provider_id)).encode())
        with self.connect() as con,con.cursor() as cur:
            self.target(cur)
            cur.execute('INSERT INTO '+pilot.REFS+' (run_id,event_key,channel,key_id,nonce,ciphertext) '
                'VALUES(%s,%s,%s,%s,%s,%s)',(pilot.RUN,key,channel,*envelope))

    def _send_payload(self,cur,key,sequence,event):
        c=self.config;kind,text=event[3:5]
        if kind=='home':payload=dict(to=c['recipient'],messaging_product='whatsapp',recipient_type='individual',**home.build_home_menu(text))
        else:
            allowed=(pilot.REASON,pilot.VISIT,pilot.EXAMS,pilot.UNSUPPORTED_AUDIO,pilot.PREF_TEXT,pilot.PREF_AUDIO)
            pilot.require(text in allowed or (event[1]=='collected' and text==pilot.intake_summary(*self.store.scope(cur)[9:12])))
            payload=dict(to=c['recipient'],messaging_product='whatsapp',recipient_type='individual',type='text',text={'body':text,'preview_url':False})
        raw=json.dumps(payload,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')
        request='owner-nav-'+key
        recipient=operator._digest(c,'operator-recipient',c['clinic'],c['recipient'])
        pd=operator._digest(c,'owner-navigation-payload-v1',c['clinic'],c['recipient'],raw.decode())
        pilot.require(operator._claim(c,request,recipient,pd))
        self._scope_event(cur,key,sequence,state='attempted')
        result=self.wire._post('messages',raw,'application/json',upload=False)
        if result.state=='accepted':self._retain(key,'text',request,result.reference)
        outcome=operator._complete_attempt(c,request,recipient,result.state,result.reference,result.error_code)
        report(phase='reply_result',sequence=sequence,reply_kind=kind,**outcome)
        return outcome

    def _send_image(self,cur,key,sequence):
        c=self.config
        root=Path(__file__).resolve().parents[1]/'private_assets'
        data=base64.b64decode(b''.join((root/f'nia_welcome_20261114.png.b64.part{i:02}').read_bytes() for i in range(1,5)),validate=True)
        pilot.require(len(data)==1931704 and hashlib.sha256(data).hexdigest()=='68d014e4d647be04fe4925a600571f172f8e01e3a3e6845953584df3f9f96eab')
        request='owner-image-'+key
        recipient=operator._digest(c,'operator-recipient',c['clinic'],c['recipient'])
        pd=operator._digest(c,'owner-welcome-image-v1',hashlib.sha256(data).hexdigest())
        pilot.require(operator._claim(c,request,recipient,pd))
        self._scope_event(cur,key,sequence,state='attempted')
        boundary='nia'+secrets.token_hex(24)
        pilot.require(boundary.encode() not in data)
        prefix=(f'--{boundary}\r\nContent-Disposition: form-data; name="messaging_product"\r\n\r\nwhatsapp\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\nimage/png\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="nia-welcome.png"\r\nContent-Type: image/png\r\n\r\n').encode('ascii')
        uploaded=self.wire._post('media',prefix+data+f'\r\n--{boundary}--\r\n'.encode('ascii'),'multipart/form-data; boundary='+boundary,upload=True)
        result=uploaded
        if uploaded.state=='accepted':
            pilot.require(type(uploaded.reference) is str and audio._MEDIA.fullmatch(uploaded.reference) is not None)
            self._scope_event(cur,key,sequence,state='attempted')
            raw=json.dumps(dict(messaging_product='whatsapp',recipient_type='individual',to=c['recipient'],type='image',image={'id':uploaded.reference}),separators=(',',':')).encode()
            result=self.wire._post('messages',raw,'application/json',upload=False)
            if result.state=='accepted':self._retain(key,'image',request,result.reference)
        outcome=operator._complete_attempt(c,request,recipient,result.state,result.reference if result is not uploaded else None,result.error_code)
        report(phase='welcome_image_result',**outcome)
        return outcome.get('provider_accepted') is True and outcome.get('result_persisted') is True

    def step(self):
        c=self.config
        with self.connect() as lease,lease.cursor() as cur:
            row=self.store.scope(cur)
            cur.execute('SELECT event_key,sequence FROM '+pilot.EVENTS+" WHERE run_id=%s AND state='queued' ORDER BY sequence LIMIT 1",(pilot.RUN,))
            found=cur.fetchone()
            if found is None:return 'waiting'
            key,sequence=found
            _,event=self._scope_event(cur,key,sequence,state='queued')
            with self.connect() as con,con.cursor() as claim:
                self.target(claim)
                claim.execute('UPDATE '+pilot.EVENTS+" SET state='attempted' WHERE run_id=%s AND event_key=%s AND state='queued' RETURNING sequence",(pilot.RUN,key))
                pilot.require(claim.fetchone()==(sequence,))
            if sequence==0 and not self._send_image(cur,key,sequence):
                with self.connect() as con,con.cursor() as finish:
                    self.target(finish)
                    finish.execute('UPDATE '+pilot.EVENTS+" SET state='unknown' WHERE run_id=%s AND event_key=%s AND state='attempted'",(pilot.RUN,key))
                return 'unconfirmed'
            result=self._send_payload(cur,key,sequence,event)
            accepted=result.get('provider_accepted') is True and result.get('result_persisted') is True
            with self.connect() as con,con.cursor() as finish:
                self.target(finish)
                finish.execute('UPDATE '+pilot.EVENTS+" SET state=%s WHERE run_id=%s AND event_key=%s AND state='attempted'",('accepted' if accepted else 'unknown',pilot.RUN,key))
            if not accepted:return 'unconfirmed'
            clip_number=event[5]
            if clip_number is not None and row[12] is True:
                clip=self.catalog.clip(clip_number);media=self.registry.lookup(clip)
                fact={1:'new_conversation',3:'awaiting_visit_type',4:'awaiting_exam_information',28:'explicit_audio_opt_in_committed'}[clip_number]
                pilot.require((clip_number!=1 or sequence==0) and (clip_number!=3 or row[7]=='visit') and (clip_number!=4 or row[7]=='exams'))
                def state():
                    current,_=self._scope_event(cur,key,sequence,state='accepted')
                    pilot.require(current[12] is True)
                    status=operator.status(c,'owner-nav-'+key)
                    pilot.require(status.get('provider_accepted') is True and status['state']!='failed')
                    from datetime import timedelta
                    deadline=min(current[5],datetime.fromtimestamp(event[2],timezone.utc)+timedelta(hours=24))
                    return audio.AudioState(c['recipient'],clip.clip_id,key,deadline,True,True,False,True,
                        frozenset((fact,'paired_text_accepted')))
                outcome=audio.send_recorded_audio_once(c,clip=clip,media_id=media,source_event=key,
                    state_loader=state,wire=self.wire,clock=lambda:datetime.now(timezone.utc),
                    request_id='owner-voice-'+key,enabled=True,
                    private_receipt_sink=lambda request,provider:self._retain(key,'audio',request,provider))
                report(phase='recorded_audio_result',sequence=sequence,clip_number=clip_number,**outcome)
                # Accepted text remains useful if audio fails; no audio replay.
            return 'processed'

    def serve(self):
        with self.connect() as owner_lock,owner_lock.cursor() as cur:
            self.target(cur)
            cur.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))',('owner-navigation-private:'+pilot.RUN,))
            pilot.require(cur.fetchone()==(True,));owner_lock.commit()
            processed=0
            try:
                while True:
                    try:result=self.step()
                    except pilot.Unavailable:break
                    if result=='unconfirmed':report(phase='stopped_uncertain_no_retry');break
                    if result=='processed':processed+=1
                    time.sleep(1)
                report(phase='finite_worker_stopped',processed_replies=processed,google_called=False)
            finally:self.close()
        return True

    def close(self):
        with self.connect() as con,con.cursor() as cur:
            self.target(cur);self.store.scope(cur,lock='FOR UPDATE',allow_closed=True)
            cur.execute("UPDATE "+pilot.RUNS+" SET enabled=FALSE,phase='stopped' WHERE run_id=%s",(pilot.RUN,))
            cur.execute("UPDATE "+pilot.EVENTS+" SET state='canceled' WHERE run_id=%s AND state='queued'",(pilot.RUN,))
        report(phase='owner_run_closed',google_called=False)

    def receipt(self):
        c=self.config;matches=0;delivered=0
        with self.connect() as con,con.cursor() as cur:
            self.target(cur);run=self.store.scope(cur,allow_closed=True)
            cur.execute('SELECT event_key,channel,key_id,nonce,ciphertext FROM '+pilot.REFS+' WHERE run_id=%s',(pilot.RUN,))
            refs=cur.fetchall()
            cur.execute("SELECT delivery_state,event_timestamp,event_key,fingerprint FROM public.nexus_meta_sandbox_events WHERE clinic_id=%s AND kind='status' AND event_timestamp>=%s ORDER BY received_at DESC LIMIT 1000",(c['clinic'],int(run[4].timestamp())-60))
            statuses=cur.fetchall()
        rd=operator._digest(c,'operator-recipient',c['clinic'],c['recipient'])
        for key,channel,key_id,nonce,ciphertext in refs:
            aad=(pilot.RUN+'\0'+key+'\0'+channel).encode()
            ref=json.loads(self.cipher.open('owner-navigation-provider-v1',aad,(key_id,nonce,ciphertext)))
            pilot.require(ref['request_id']=={'text':'owner-nav-','audio':'owner-voice-','image':'owner-image-'}[channel]+key
                and type(ref['provider_id']) is str and operator._PROVIDER.fullmatch(ref['provider_id']) is not None)
            pd=operator._digest(c,'operator-provider',c['clinic'],audio.PHONE,rd,ref['provider_id'])
            rows=[]
            for state,ts,event,fp in statuses:
                if state in ('sent','delivered','read','failed') and type(ts) is int and event==operator._digest(c,'key',c['clinic'],'status',ref['provider_id'],state,str(ts)) and fp==operator._digest(c,'fp',c['clinic'],'status',ref['provider_id'],str(ts),state,c['recipient']):rows.append((pd,state,None))
            if rows:operator._store_operator_receipts(c,rd,rows,batch=False,other_items=False)
            result=operator.status(c,ref['request_id']);matches+=len(rows);delivered+=result.get('delivery_confirmed') is True
            report(phase='signed_receipt',channel=channel,sequence_key=key,matching_statuses=len(rows),**result)
        report(phase='receipt_summary',references=len(refs),matching_statuses=matches,delivered=delivered)
        return True


def main():
    phase='inputs'
    try:
        args=sys.argv[1:];pilot.require(args and args[0] in ('--prepare-approved','--serve','--receipt','--close'))
        if args[0]=='--prepare-approved':pilot.require(args[1:]==[pilot.APPROVAL])
        else:pilot.require(len(args)==1)
        private=PrivateOwnerNavigation(os.environ);phase=args[0][2:]
        if phase=='prepare-approved':private.prepare_navigation(args[1])
        elif phase=='serve':private.serve()
        elif phase=='close':private.close()
        else:private.receipt()
        return 0
    except Exception:
        report(phase=phase,outcome='UNCONFIRMED_NO_AUTOMATIC_RETRY',google_called=False)
        return 2


if __name__=='__main__':raise SystemExit(main())
