"""Gera painel de demonstração 100% offline, sem pacientes reais.

Executar: python demo_painel.py
Saída: painel_nexus_demo.html / painel_nexus_demo.json
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import random
from zoneinfo import ZoneInfo

from nexus_adaptacao.dashboard import OperationalEvent, SlotState, build_report

DIR = Path(__file__).resolve().parent
TZ = ZoneInfo("America/Sao_Paulo")
END = datetime(2026, 10, 21, 0, 0, tzinfo=TZ)
CLINICS = {
    "horizonte": "Clínica Horizonte",
    "movimento": "Espaço Movimento",
    "aurora": "Centro Aurora",
}
SPECIALTIES = ["Medicina", "Odontologia", "Fisioterapia", "Psicologia", "Nutrição", "Estética"]
PRICES = {"Medicina": "280.00", "Odontologia": "250.00", "Fisioterapia": "150.00", "Psicologia": "200.00", "Nutrição": "180.00", "Estética": "220.00"}


def get_demo_data():
    rng = random.Random(26102026)
    events: list[OperationalEvent] = []
    slots: list[SlotState] = []
    serial = 0
    for days_ago in range(30, 0, -1):
        date = END - timedelta(days=days_ago)
        if date.weekday() >= 6:
            continue
        for clinic_index, clinic in enumerate(CLINICS):
            # Rotação de áreas, sempre com profissionais de mais de uma especialidade.
            active = SPECIALTIES[clinic_index*2:] + SPECIALTIES[:clinic_index*2]
            for specialty in active[:4]:
                for time_index in range(9):
                    start = date.replace(hour=8 + time_index)
                    status = rng.choices(["ocupado", "livre", "bloqueado"], [76, 18, 6])[0]
                    slots.append(SlotState(f"vaga-demo-{clinic}-{date:%Y%m%d}-{specialty}-{time_index}",clinic,start,specialty,status))
                for kind, upper in [
                    ("cancel_confirmed",2), ("offer_prepared",4),
                    ("offer_declined",1), ("offer_expired",1),
                    ("advance_confirmed",2), ("human_escalation",1),
                ]:
                    for n in range(rng.randint(0, upper)):
                        serial += 1
                        at = date.replace(hour=9 + n)
                        events.append(OperationalEvent(f"evento-{serial}",clinic,at,kind,specialty,
                                                       booking_ref=f"demoadvance-{serial}" if kind == "advance_confirmed" else None))
                for n in range(rng.randint(0,2)):
                    serial += 1
                    origin = rng.choices(["cancelamento", "cascata", "vaga_preexistente"],[5,3,2])[0]
                    value = None if rng.random() < 0.10 else PRICES[specialty]
                    events.append(OperationalEvent(f"evento-{serial}",clinic,date.replace(hour=14+n),
                                                   "new_booking_confirmed",specialty,
                                                   booking_ref=f"novoficticio-{serial}",origin=origin,value_brl=value))
    matrix = {}
    for clinic in ("todas",*CLINICS.keys()):
        for specialty in ("todas",*SPECIALTIES):
            for days in (7, 14, 30):
                query = build_report(events,slots,
                                     clinic_id=None if clinic=="todas" else clinic,
                                     specialty=None if specialty=="todas" else specialty,
                                     start=END-timedelta(days=days),end=END)
                matrix[f"{clinic}|{specialty}|{days}"] = query
    return {"clinics":CLINICS,"specialties":SPECIALTIES,"end":END.isoformat(),
            "matrix":matrix,"data_origin":"Dados 100% fictícios de demonstração, sem consultas reais.",
            "version":"demo-painel-1.0"}


def main():
    data = get_demo_data()
    json_path = DIR / "painel_nexus_demo.json"
    json_path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    template = (DIR / "painel_template.html").read_text(encoding="utf-8")
    payload = json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    html = template.replace('/*__DEMO_DATA__*/null',payload)
    html_path = DIR / "painel_nexus_demo.html"
    html_path.write_text(html,encoding="utf-8")
    default = data["matrix"]["todas|todas|30"]
    print(f"Painel: {html_path} ({html_path.stat().st_size} bytes)")
    print(f"Relatório fictício (30 dias): {default['new_bookings']} novos encaixes; "
          f"{default['advances']} antecipações; R$ {default['potential_brl']} potencial bruto.")
    print("Não consulta Google Agenda, não envia mensagens nem altera agendamentos.")


if __name__ == '__main__':
    main()
