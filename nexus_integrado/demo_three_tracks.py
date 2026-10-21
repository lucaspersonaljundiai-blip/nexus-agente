"""Demonstrate three offline modules without patients, providers, or money."""
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from decimal import Decimal
import json
from nexus_adaptacao.billing import BillingLedger, SIMULATION_PLANS
from nexus_adaptacao.billing_gateway import SimulatedServiceDelivery
from nexus_adaptacao.billing_forecast import CostAssumptions,forecast,compare_plans
from nexus_adaptacao.commercial_pipeline import Prospect, ProspectStore


def run():
    t=datetime(2026,10,20,15,tzinfo=timezone.utc)
    with TemporaryDirectory() as td:
        path=Path(td)/'test_billing.sqlite'
        ledger=BillingLedger(path,hmac_key=b'L'*32)
        ledger.lock_month('clinic-demo','2026-10',SIMULATION_PLANS['essencial'],observation=True)
        bridge=SimulatedServiceDelivery(path,'clinic-demo',phone_number_id='112233445566',
                                         app_secret=b'S'*32,ledger=ledger)
        for i,patient in enumerate(('mock-person-A','mock-person-A','mock-person-B')):
            message_id=f'mock.reply.{i}'
            bridge.register_mock_reply(message_id=message_id,patient_external_id=patient,consent=True)
            raw,sig=bridge.signed_fixture(message_id,'delivered',t)
            bridge.receive_signed_fixture(raw,sig,now=t)
        # offers and reminders must not count as patient service replies
        bridge.register_mock_reply(message_id='mock.offer.1',patient_external_id='mock-person-C',
                                   kind='offer',consent=True)
        raw,sig=bridge.signed_fixture('mock.offer.1','delivered',t)
        bridge.receive_signed_fixture(raw,sig,now=t)
        month=ledger.monthly_summary('clinic-demo','2026-10')

        assumptions=CostAssumptions(Decimal('3'),Decimal('.06'),Decimal('.10'),
                                    Decimal('50'),Decimal('3'))
        prices=compare_plans(350,assumptions)
        free=forecast(SIMULATION_PLANS['essencial'],350,assumptions,observation=True)

        crm=ProspectStore(Path(td)/'commercial.sqlite')
        for i in range(1,5):
            lead=Prospect(f'c{i}','clinic',f'Clínica Fictícia {i}',
                          f'https://sample-{i}.example.org','SP',
                          'https://example.org/public-directory','Hipótese: várias agendas', '2026-10-20')
            crm.add(lead)
            crm.change_stage(lead.lead_id,'interested',contact_authorized=True)
        for i in range(1,4):crm.select_founder(f'c{i}')
        fourth='blocked'
        try:crm.select_founder('c4')
        except ValueError:pass
        else:fourth='accepted_incorrectly'
        result={'demo_only':True,'messages_sent':0,'google_events_modified':0,
                'invoices_generated':0,'clinic_billing_observation':month,
                'unit_economics_example':prices,'observer_cost_example':free,
                'founders':crm.summary(),'fourth_founder':fourth,
                'commercial_agent_autonomous':False}
        return result

if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2))