"""Episode cancellation isolation against scripted SQL, not PostgreSQL/E2E."""
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

import test_family_cancel_integration_pg as legacy
from nexus_adaptacao import family_cancel_integration_pg as m
from nexus_adaptacao.family_calendar_write_pg import _encode


class Cursor:
    def __init__(self, case):
        self.case=case;self.rows=[];self.calls=[];self.rowcount=1
    def fetchone(self):
        return self.rows.pop(0) if self.rows else None
    def execute(self, sql, args=()):
        self.calls.append((sql,args));self.rows=[];self.rowcount=1
        c=self.case;f=c.f
        if sql=='SELECT CLOCK_TIMESTAMP()':self.rows=[(f.now,)]
        elif sql==m.origin.SHARED_OCCUPANCY_LOCK_SQL:pass
        elif sql.startswith('SELECT j.binding_json'):
            assert 'b.confirmation_event_digest=j.source_event_digest' in sql
            if len(args)==3:
                assert 'j.booking_id=%s' in sql
                ids=[args[2]] if args[2] in c.bindings else []
            else:
                assert 'current_booking.active=TRUE AND current_booking.pending IS NULL' in sql
                ids=[k for k,v in c.current.items() if v==(True,None)]
            for key in ids:
                b=c.bindings[key]
                self.rows.append((_encode(b),'applied',b.intent.event_id,f.etag,b.source_event_digest,f.offer,True,'PAI'))
        elif sql.startswith('SELECT confirmation_event FROM'):
            key=(args[3],args[2]);record=c.confirmations.get(key)
            if record:self.rows=[(record[3],)]
        elif sql.startswith('INSERT INTO nexus_family_cancel_confirmations'):
            assert 'booking_id' in sql
            clinic,contact,revision,challenge,snapshot,event,expires,booking=args
            c.confirmations[(booking,revision)]=[challenge,snapshot,expires,None,None,None]
        elif sql.startswith('SELECT challenge,snapshot_json'):
            assert 'AND booking_id=%s' in sql
            matches=[(r,record) for (b,r),record in c.confirmations.items() if b==args[2]]
            if matches:self.rows=[tuple(max(matches)[1][:4])]
        elif sql.startswith('UPDATE nexus_family_cancel_confirmations SET confirmation_event'):
            event,digest,operation,clinic,contact,revision,challenge,booking=args
            row=c.confirmations[(booking,revision)]
            if row[0]!=challenge or row[3] is not None:self.rowcount=0
            else:row[3:]=[event,digest,operation]
        elif sql.startswith('UPDATE nexus_family_cancel_confirmations SET expires_at'):
            c.confirmations[(args[3],args[2])][2]=f.now
        elif sql.startswith('SELECT snapshot_json,confirmation_event'):
            matches=[(b,r) for (b,_),r in c.confirmations.items() if r[5]==args[2]]
            self.rows=[(r[1],r[3],r[4],r[2],r[0],b) for b,r in matches]
        else:raise AssertionError('Unexpected SQL '+sql)


class EpisodeCancellationTests(unittest.TestCase):
    def setUp(self):
        self.f=legacy.Tests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;f.engine.provider.episodes_enabled=True
        newer=replace(f.binding,intent=replace(f.binding.intent,booking_id='booking-new',operation_id='create-new'),source_event_digest='d'*64)
        self.bindings={'booking':f.binding,'booking-new':newer}
        self.current={'booking':(True,None),'booking-new':(False,None)}
        self.confirmations={};self.cur=Cursor(self)
        def snapshot(cur,clinic,contact):
            binding,etag,role=f.engine._booking(cur,clinic,contact)
            ref=replace(f.ref,booking_id=binding.intent.booking_id,event_id=binding.intent.event_id,
                        confirmation_ref=binding.source_event_digest)
            return m._json(dict(origin=m.origin._canonical(ref),etag=etag,role=role)),binding
        self.snapshot=snapshot
        self.patcher=patch.object(f.engine,'_snapshot',side_effect=snapshot)
        self.patcher.start();self.addCleanup(self.patcher.stop)
    def turn(self,text,kind='text',event='b'*64):
        plan={};pending={};f=self.f
        reply=f.engine.turn(self.cur,scope=f.scope,clinic='clinic',contact=f.contact,
            text=text,input_kind=kind,event_digest=event,digest_key=b'k'*32,reply_plan=plan,pending=pending)
        return reply,plan,pending
    def challenge(self):
        return self.turn('CANCELAR')[1]['interactive']['action']['buttons'][0]['reply']['id']
    def successor(self):
        self.current={'booking':(False,None),'booking-new':(True,None)}
    def test_old_button_cannot_confirm_new_episode_and_history_preserved(self):
        old=self.challenge();history=deepcopy(self.confirmations)
        self.successor();new=self.challenge()
        self.assertNotEqual(old,new)
        self.assertIn('nao vale',self.turn(old,'button_reply')[0])
        self.assertEqual(self.confirmations[('booking',0)],history[('booking',0)])
        self.assertIsNone(self.confirmations[('booking-new',0)][3])
        self.turn(new,'button_reply','e'*64)
        self.assertEqual(self.confirmations[('booking-new',0)][3],'e'*64)
        self.assertIsNone(self.confirmations[('booking',0)][3])
    def test_historical_load_pins_old_booking_not_current_successor(self):
        self.turn(self.challenge(),'button_reply','c'*64)
        old=deepcopy(self.confirmations[('booking',0)])
        self.successor();self.challenge()
        cmd,_,_=self.f.engine._load(self.cur,'clinic',self.f.contact,old[5])
        self.assertEqual(cmd.intent.booking_id,'booking')
        self.assertEqual(cmd.origin.booking_id,'booking')
        self.assertEqual(self.confirmations[('booking',0)],old)
        self.assertEqual(self.cur.calls[-1][1],('clinic',self.f.contact,'booking'))
    def test_stored_confirmation_episode_mismatch_is_rejected(self):
        self.turn(self.challenge(),'button_reply','c'*64)
        old=self.confirmations.pop(('booking',0))
        self.confirmations[('booking-new',0)]=old
        with self.assertRaisesRegex(PermissionError,'Stored confirmation episode'):
            self.f.engine._load(self.cur,'clinic',self.f.contact,old[5])
    def test_unknown_pending_and_multiple_current_fail_closed(self):
        self.current={'booking':(True,'unknown'),'booking-new':(False,None)}
        with self.assertRaises(PermissionError):self.challenge()
        self.assertEqual(self.confirmations,{})
        self.current={'booking':(True,None),'booking-new':(True,None)}
        with self.assertRaises(PermissionError):self.challenge()
    def test_back_keeps_historical_unconfirmed_challenge(self):
        _,plan,_=self.turn('CANCELAR')
        back=plan['interactive']['action']['buttons'][1]['reply']['id']
        original=deepcopy(self.confirmations[('booking',0)])
        self.assertEqual(self.turn(back,'button_reply')[0],'Agendamento mantido.')
        kept=self.confirmations[('booking',0)]
        self.assertEqual(kept[:2],original[:2]);self.assertIsNone(kept[3])
        self.assertEqual(kept[2],self.f.now)
        self.assertFalse(any(sql.startswith('DELETE') for sql,_ in self.cur.calls))
    def test_revision_one_is_not_another_episode(self):
        self.f.engine.reschedule_enabled=True
        original=self.snapshot
        def revised(*args):
            raw,binding=original(*args)
            return m._json(dict(m.json.loads(raw),booking_revision=1)),binding
        self.f.engine._snapshot.side_effect=revised
        with self.assertRaisesRegex(PermissionError,'Only one reschedule'):
            self.turn('REMARCAR')
        self.assertEqual(self.confirmations,{})

if __name__=='__main__':unittest.main()
