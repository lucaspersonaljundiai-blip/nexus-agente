"""Verificação sintética do quadro Prontuário no Render.

Uma execução gera prontuário em diretório temporário, verifica permissão
médica, isolamento do briefing e ausência de vazamento no WhatsApp, depois
apaga o arquivo. Nenhum paciente real, API externa ou mensagem enviada.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta

from .patient_history import PatientHistoryStore, HistoryPrincipal
from .briefing_view import build_briefing_view


def run_medical_record_smoke() -> dict:
    utc=timezone.utc
    now=datetime(2026,10,22,17,tzinfo=utc)
    with tempfile.TemporaryDirectory(prefix="nexus-medical-fake-") as directory:
        store=PatientHistoryStore(Path(directory)/"fake.sqlite")
        clinic="clinic_medical_smoke"
        doctor=HistoryPrincipal(clinic,"clinician")
        reception=HistoryPrincipal(clinic,"scheduler")
        store.book(reception,event_ref="appt_created",appointment_ref="fake_appt",
            patient_ref="fake_patient",professional_ref="fake_doctor",
            specialty="odontologia",visit_kind="primeira_consulta",
            payment_mode="particular",starts_at=now+timedelta(days=1),
            ends_at=now+timedelta(days=1,hours=1),occurred_at=now)
        store.record_context(reception,entry_ref="fake_reason",appointment_ref="fake_appt",
            occurred_at=now,kind="motivo_informado",content="motivo ficticio",
            source="paciente")
        store.record_context(reception,entry_ref="fake_exams",appointment_ref="fake_appt",
            occurred_at=now,kind="exames_previstos",content="nao tenho exames",
            source="paciente")
        before=build_briefing_view(store,doctor,"fake_appt")
        if before["painel"]["prontuario"]["registros"]:
            raise AssertionError("Medical record must be empty by default")
        try:
            store.record_context(reception,entry_ref="forbidden",appointment_ref="fake_appt",
                occurred_at=now,kind="nota_prontuario",content="nao permitido",source="paciente")
        except PermissionError:
            pass
        else:
            raise AssertionError("Reception can write a medical note")
        store.record_context(doctor,entry_ref="doctor_note",appointment_ref="fake_appt",
            occurred_at=now,kind="nota_prontuario",content="Nota ficticia opcional",
            source="profissional")
        after=build_briefing_view(store,doctor,"fake_appt")
        records=after["painel"]["prontuario"]["registros"]
        if len(records)!=1 or records[0]["conteudo"]!="Nota ficticia opcional":
            raise AssertionError("Doctor note not visible")
        if after["resumo_whatsapp"] != before["resumo_whatsapp"]:
            raise AssertionError("Record leaked into WhatsApp briefing")
        if records[0]["conteudo"] in str(after["resumo_whatsapp"]):
            raise AssertionError("Clinical note leaked")
        if after["painel"]["observacoes"]:
            raise AssertionError("Record leaked into separate observations tab")
    return {
        "passed":True, "data":"synthetic_only", "patient_records_persisted":0,
        "doctor_only":True,"three_field_briefing_unchanged":True,
        "external_whatsapp_messages":0,"google_appointments_modified":0,
    }
