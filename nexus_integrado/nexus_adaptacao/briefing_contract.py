"""Exact professional briefing whitelist; administrative data stays in other tabs."""
from __future__ import annotations

import unicodedata


_UNINFORMATIVE_EXAM_ANSWERS = frozenset({
    "sim", "tenho", "tenho exame", "tenho exames", "vou levar",
    "vou levar exames", "vou apresentar exames", "nao sei",
    "nao", "nenhum", "sem exames", "a confirmar", "talvez",
    "sim tenho exame", "sim tenho exames", "tenho uns exames",
    "vou levar alguns exames", "vou apresentar alguns exames",
    "nao tenho exames", "nao possuo exames", "nao vou levar exames",
})


def _normalized_answer(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    no_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    for punctuation in ",;:!?.":
        no_accents = no_accents.replace(punctuation, " ")
    return " ".join(no_accents.split())


def professional_briefing(record: dict, *, require_complete: bool = False) -> dict:
    """Only motive, first/return, examination presence and descriptions.

    This function accepts an untrusted mixed record, never echoes extra keys.
    No inference, diagnostic content generation, or separate tabs are created.
    """
    if not isinstance(record, dict):
        raise TypeError("Registro inválido")
    if type(require_complete) is not bool:
        raise ValueError("Modo de briefing inválido")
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
        if any(not isinstance(x, str) or not x.strip() or len(x) > 120
               or _normalized_answer(x) in _UNINFORMATIVE_EXAM_ANSWERS
               for x in exams):
            raise ValueError("Quais exames devem ser identificados")
    elif exams not in (None, (), []):
        raise ValueError("Exames não informados devem ficar vazios")
    if require_complete and (kind == "nao_informado" or has_exams is None):
        raise ValueError("Briefing incompleto: perguntar ao paciente")
    return {"motivo_consulta": motive.strip(), "tipo_consulta": kind,
            "possui_exames": has_exams,
            "quais_exames": [x.strip() for x in exams] if has_exams else []}
