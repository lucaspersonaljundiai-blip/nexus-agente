"""Finite solo TEST configuration. No invented availability, credentials or I/O."""
from dataclasses import dataclass
from datetime import datetime,timedelta
import json
import os
import re

from nexus_integrado.nexus_adaptacao.rules import Slot, ServiceProfile, Practitioner, OfferRequest, available_options
from .v8_solo_medical_approval import is_v8_run


def unique(pairs):
    if len(dict(pairs))!=len(pairs):raise ValueError()
    return dict(pairs)


def _recipient_ok(value):
    """The solo test number, or (only with NEXUS_V8_MULTI_PATIENT=YES) any Brazilian mobile number."""
    return value=='5511995814886' or (os.environ.get('NEXUS_V8_MULTI_PATIENT')=='YES'
                                       and re.fullmatch(r'55[1-9][0-9]9[0-9]{8}',value) is not None)


@dataclass(frozen=True)
class SoloPilotConfig:
    run_id:str
    offer_ref:str
    recipient:str
    service_id:str
    slot_id:str
    start:datetime
    end:datetime
    opens_at:datetime
    closes_at:datetime
    authority_until:datetime
    calendar_summary:str
    additional_slots: tuple[tuple[str,datetime,datetime], ...] = ()

    @classmethod
    def parse(cls,raw,*,now):
        data=json.loads(raw,object_pairs_hook=unique)
        if type(data) is not dict or set(data)-{'additional_slots'}!=set(cls.__dataclass_fields__)-{'additional_slots'}:
            raise ValueError()
        for name in ('start','end','opens_at','closes_at','authority_until'):
            data[name]=datetime.fromisoformat(data[name])
            if data[name].tzinfo is None or data[name].utcoffset() is None:raise ValueError()
        additional = data.pop('additional_slots', [])
        if (type(additional) is not list or len(additional)>7
                or any(type(item) is not dict or set(item)!={'slot_id','start','end'} for item in additional)):
            raise ValueError()
        c=cls(**data, additional_slots=tuple((item['slot_id'], datetime.fromisoformat(item['start']),
                                              datetime.fromisoformat(item['end'])) for item in additional))
        if (not re.fullmatch(r'nia-v6-[a-z0-9-]{5,40}',c.run_id)
                or any(type(v) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}',v)
                       for v in (c.offer_ref,c.service_id,c.slot_id))
                or type(c.recipient) is not str or not _recipient_ok(c.recipient)
                or not c.opens_at<=now<c.closes_at<=c.authority_until
                or not timedelta(minutes=5)<=c.closes_at-c.opens_at<=timedelta(minutes=20)
                or not timedelta(0)<=c.authority_until-c.closes_at<=timedelta(minutes=10)
                or not now+timedelta(minutes=5)<c.start<c.end<=now+timedelta(days=2)
                or c.end-c.start!=timedelta(minutes=30)
                or c.calendar_summary!='NEXUS — Testes'):
            raise ValueError('Exact finite solo TEST configuration required')
        if (c.additional_slots and not is_v8_run(c.run_id)
                or len({item[0] for item in c.intervals}) != len(c.intervals)
                or len({item[1] for item in c.intervals}) != len(c.intervals)):
            raise ValueError('Distinct V8 test slots required')
        for slot_id, start, end in c.intervals:
            if (type(slot_id) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}',slot_id)
                    or start.utcoffset() is None or end.utcoffset() is None
                    or not now+timedelta(minutes=5)<start<end<=now+timedelta(days=2)
                    or end-start!=timedelta(minutes=30)
                    or is_v8_run(c.run_id) and (start.second or start.microsecond)):
                raise ValueError('Invalid test slot interval')
        return c

    @property
    def intervals(self):
        return ((self.slot_id,self.start,self.end), *self.additional_slots)

    def slot(self,binding):
        return Slot(self.slot_id,self.service_id,binding['professional_id'],binding['unit_id'],
                    self.start,self.end,source_version=self.offer_ref)

    def eligible(self,binding,*,now):
        return bool(self.available_slots(binding, (), now=now))

    def slots(self,binding):
        return tuple(Slot(slot_id,self.service_id,binding['professional_id'],binding['unit_id'],
                          start,end,source_version=self.offer_ref) for slot_id,start,end in self.intervals)

    def available_slots(self,binding,blockers,*,now):
        professional = Practitioner(binding['professional_id'],frozenset({'test'}),frozenset({self.service_id}))
        return available_options(OfferRequest(self.service_id,'v6-solo-test',True),
            ServiceProfile(self.service_id,'test',30,minimum_notice_minutes=5),
            {professional.professional_id: professional}, self.slots(binding), blockers, now=now)

    def ingress_binding(self,clinic):
        return dict(run_id=self.run_id,clinic_id=clinic,sender=self.recipient,
                    phone_id='1368227223044885',offer_ref=self.offer_ref)
