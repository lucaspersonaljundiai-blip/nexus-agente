"""Demonstração offline, com pessoas e vagas totalmente fictícias."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from nexus_adaptacao import (
    Appointment, OfferRequest, Practitioner, ServiceProfile, Slot,
    available_options, format_options_message,
)

TZ = ZoneInfo("America/Sao_Paulo")
now = datetime(2026, 10, 20, 9, 0, tzinfo=TZ)
start = datetime(2026, 10, 22, 9, 0, tzinfo=TZ)
service = ServiceProfile("avaliacao", "fisioterapia", 50, frozenset({"sala_1"}))
request = OfferRequest("avaliacao", "paciente_ficticio", contact_authorized=True)
professionals = {"fisio_1": Practitioner("fisio_1", frozenset({"fisioterapia"}))}
slots = [
    Slot("opcao_1", "avaliacao", "fisio_1", "unidade_teste", start, start + timedelta(hours=1), frozenset({"sala_1"})),
    Slot("opcao_2", "avaliacao", "fisio_1", "unidade_teste", start+timedelta(hours=3), start+timedelta(hours=4), frozenset({"sala_1"})),
    Slot("opcao_3", "avaliacao", "fisio_1", "unidade_teste", start+timedelta(days=1), start+timedelta(days=1, hours=1), frozenset({"sala_1"})),
]
occupied = [Appointment("ocupado_1", "outro_paciente_ficticio", "fisio_1", "unidade_teste", start, start+timedelta(minutes=50), frozenset({"sala_1"}))]
options = available_options(request, service, professionals, slots, occupied, now=now)
print(f"Ofertas válidas (vagas fictícias): {len(options)} / {len(slots)}")
print(format_options_message(options))
print("Nenhuma alteração foi feita em calendários ou mensagens reais.")
