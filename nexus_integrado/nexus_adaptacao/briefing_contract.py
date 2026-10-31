"""Exact professional briefing whitelist; administrative data stays in other tabs."""
from __future__ import annotations


def professional_briefing(record: dict) -> dict:
    """Only motive, first/return, examination presence and descriptions.

    This function accepts an untrusted mixed record, never echoes extra keys.
    No inference, diagnostic content generation, or separate tabs are created.
    """
    if not isinstance(record, dict):
        raise TypeError("Registro inválido")
    allowed = ("motivo_consulta", "tipo_consulta", "possui_exames", "quais_exames")
    if not all(key in record for key in allowed):
        raise ValueError("Briefing incompleto")
    motive = record["motivo_consulta"]
    kind = record["tipo_consulta"]
    has_exams = record["possui_exames"]
    exams = record["quais_exames"]
    if not isinstance(motive, str) or not motive.strip() or len(motive) > 400:
        raise ValueError("Motivo inválido")
    if kind not in ("primeira_consulta", "retorno", "nao_informado") or type(kind) is not str:
        raise ValueError("Tipo inválido")
    if has_exams is not None and type(has_exams) is not bool:
        raise ValueError("Estado de exames inválido")
    if has_exams:
        if not isinstance(exams, (list, tuple)) or not 1 <= len(exams) <= 10:
            raise ValueError("Exames inválidos")
        if any(not isinstance(x, str) or not x.strip() or len(x) > 120 for x in exams):
            raise ValueError("Exame inválido")
    elif exams not in (None, (), []):
        raise ValueError("Exames não informados devem ficar vazios")
    return {"motivo_consulta": motive.strip(), "tipo_consulta": kind,
            "possui_exames": has_exams,
            "quais_exames": [x.strip() for x in exams] if has_exams else []}


def professional_briefing_text(record: dict) -> str:
    """Exactly three lines, using the existing whitelist; never echo extra fields."""
    value=professional_briefing(record)
    if value['tipo_consulta'] not in ('primeira_consulta','retorno'):
        raise ValueError('Tipo de consulta obrigatório')
    clean=lambda text:' '.join(text.split())
    kind='Primeira consulta' if value['tipo_consulta']=='primeira_consulta' else 'Retorno'
    exams=('; '.join(clean(x) for x in value['quais_exames']) if value['possui_exames']
           else 'Não' if value['possui_exames'] is False else 'Não informado')
    return f"Motivo: {clean(value['motivo_consulta'])}\nConsulta: {kind}\nExames: {exams}"
