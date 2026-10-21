"""Camada complementar para adaptar o NEXUS a serviços de diversas especialidades.

Não conecta nem modifica agendas reais. Interface independente do motor histórico 0.9.
"""
from .rules import (
    Appointment, Eligibility, OfferRequest, Practitioner, ServiceProfile,
    Slot, available_options, evaluate_slot, format_options_message
)

__all__ = [
    "Appointment", "Eligibility", "OfferRequest", "Practitioner", "ServiceProfile",
    "Slot", "available_options", "evaluate_slot", "format_options_message"
]
