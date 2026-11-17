"""Finite solo TEST configuration. No invented availability, credentials or I/O."""
from dataclasses import dataclass
from datetime import datetime,timedelta
import json
import re

from nexus_integrado.nexus_adaptacao.rules import Slot,ServiceProfile,Practitioner,OfferRequest,evaluate_slot


def unique(pairs):
    if len(dict(pairs))!=len(pairs):raise ValueError()
    return dict(pairs)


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

    @classmethod
    def parse(cls,raw,*,now):
        data=json.loads(raw,object_pairs_hook=unique)
        if type(data) is not dict or set(data)!=set(cls.__dataclass_fields__):raise ValueError()
        for name in ('start','end','opens_at','closes_at','authority_until'):
            data[name]=datetime.fromisoformat(data[name])
            if data[name].tzinfo is None or data[name].utcoffset() is None:raise ValueError()
        c=cls(**data)
        if (not re.fullmatch(r'nia-v6-[a-z0-9-]{5,40}',c.run_id)
                or any(type(v) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}',v)
                       for v in (c.offer_ref,c.service_id,c.slot_id))
                or type(c.recipient) is not str or c.recipient!='5511995814886'
                or not c.opens_at<=now<c.closes_at<=c.authority_until
                or not timedelta(minutes=5)<=c.closes_at-c.opens_at<=timedelta(minutes=20)
                or not timedelta(0)<=c.authority_until-c.closes_at<=timedelta(minutes=10)
                or not now+timedelta(minutes=5)<c.start<c.end<=now+timedelta(days=2)
                or c.end-c.start!=timedelta(minutes=30)
                or c.calendar_summary!='NEXUS — Testes'):
            raise ValueError('Exact finite solo TEST configuration required')
        return c

    def slot(self,binding):
        return Slot(self.slot_id,self.service_id,binding['professional_id'],binding['unit_id'],
                    self.start,self.end,source_version=self.offer_ref)

    def eligible(self,binding,*,now):
        slot=self.slot(binding)
        result=evaluate_slot(OfferRequest(self.service_id,'v6-solo-test',True),
            ServiceProfile(self.service_id,'test',30,minimum_notice_minutes=5),
            Practitioner(binding['professional_id'],frozenset({'test'}),frozenset({self.service_id})),
            slot,(),now=now)
        return result.permitted is True

    def ingress_binding(self,clinic):
        return dict(run_id=self.run_id,clinic_id=clinic,sender=self.recipient,
                    phone_id='1368227223044885',offer_ref=self.offer_ref)
