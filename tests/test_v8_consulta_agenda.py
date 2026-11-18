from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from nexus_integrado.nexus_adaptacao.google_readonly import CalendarReadOnlyError, fetch_google_busy_snapshot
from nexus_integrado.nexus_adaptacao.rules import Appointment, OfferRequest, Practitioner, ServiceProfile, Slot
from scripts.v8_atendimento import Atendimento, FUSO


class ConsultaAgenda(unittest.TestCase):
    def setUp(self):
        self.nia = Atendimento()
        for entrada in ("Oi", "texto", "confirmar", "avaliação", "confirmar",
                        "retorno", "confirmar", "não", "confirmar"):
            self.nia.receber(entrada)
        self.agora = datetime(2026, 11, 18, 8, tzinfo=FUSO)
        self.inicios = [self.agora + timedelta(days=d, hours=h) for d in (1, 2) for h in (1, 2, 3)]
        self.vagas = [Slot(str(i), "consulta", "dentista", "unidade", h, h + timedelta(minutes=30))
                      for i, h in enumerate(self.inicios)]
        self.paginas = Mock()
        self.lido = self.agora

    def ler(self, calendario, profissional, unidade, inicio, fim):
        return fetch_google_busy_snapshot(calendar_id=calendario, professional_id=profissional,
            unit_id=unidade, period_start=inicio, period_end=fim, bearer_token="ficticio",
            page_loader=self.paginas, fetched_at=self.lido)

    def consultar(self, locais=()):
        return self.nia.consultar_agenda(transporte=SimpleNamespace(busy=self.ler), calendario="agenda-teste",
            profissional=Practitioner("dentista", frozenset({"teste"})), unidade="unidade",
            pedido=OfferRequest("consulta", "paciente", True), servico=ServiceProfile("consulta", "teste", 30),
            vagas=self.vagas, compromissos_locais=locais, relogio=lambda: self.agora)

    def test_bloqueios_do_google_e_locais_em_dois_dias(self):
        h = self.inicios[1]
        evento = dict(id="ocupado", status="confirmed", start={"dateTime": h.isoformat()},
                      end={"dateTime": (h + timedelta(minutes=30)).isoformat()})
        self.paginas.side_effect = [{"items": [], "nextPageToken": "p2"}, {"items": [evento]}]
        h = self.inicios[-1]
        local = Appointment("a", "outro", "dentista", "unidade", h, h + timedelta(minutes=30))
        saida = self.consultar([local])
        self.assertEqual([m.texto.splitlines() for m in saida if m.canal == "texto"],
                         [["19/11/2026", "09:00", "11:00"], ["20/11/2026", "09:00", "10:00"]])

    def test_segunda_pagina_incompleta(self):
        self.paginas.side_effect = [{"items": [], "nextPageToken": "p2"}, {}]
        with self.assertRaises(CalendarReadOnlyError):
            self.consultar()
        self.assertEqual(self.nia.etapa, "consulta_agenda")
        self.assertFalse(self.nia.horarios)

    def test_leitura_expirada(self):
        self.lido -= timedelta(minutes=10)
        self.paginas.return_value = {"items": []}
        with self.assertRaises(CalendarReadOnlyError):
            self.consultar()
        self.assertFalse(self.nia.horarios)
