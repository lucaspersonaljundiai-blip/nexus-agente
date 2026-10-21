"""Finite, public, read-only NEXUS guided demo using fictional choices.

No forms, JavaScript, queries, cookies, persistence, appointment booking,
network calls or actual user data. All route paths, labels and links are
hardcoded and allowlisted. The mock options are independent of the v4 fixture:
they are NOT availability returned by Google or any real clinic.
"""
from __future__ import annotations

from html import escape

# The four times below are an illustrative *scenario*, not claimed availability.
# Each branch can be traversed through ordinary GET links with no input fields.
_EXAMPLE = {
    "/simulacao": (
        "Qual é sua preferência?",
        "Exemplo fictício: o assistente começa perguntando se é melhor um dia "
        "ou horário específico, antes de apresentar vagas ilustrativas.",
        (("Tenho preferência por dia", "/simulacao/dia"),
         ("Tenho preferência por horário", "/simulacao/horario"),
         ("Não tenho preferência", "/simulacao/livre")),
    ),
    "/simulacao/dia": (
        "Escolha um dia fictício",
        "Uma enquete com dias diferentes facilita escolher com um clique.",
        (("Dia A (exemplo)", "/simulacao/dia-a"),
         ("Dia B (exemplo)", "/simulacao/dia-b")),
    ),
    "/simulacao/horario": (
        "Escolha um horário fictício",
        "Se o horário for mais importante, a próxima enquete mostra quais "
        "dias ilustrativos apresentam esse horário.",
        (("09h (exemplo)", "/simulacao/hora-09"),
         ("14h (exemplo)", "/simulacao/hora-14")),
    ),
    "/simulacao/livre": (
        "Escolha uma combinação fictícia",
        "Estas opções não vieram de calendário e não garantem disponibilidade.",
        (("Dia A — 09h", "/simulacao/revisar-a-09"),
         ("Dia A — 14h", "/simulacao/revisar-a-14"),
         ("Dia B — 09h", "/simulacao/revisar-b-09"),
         ("Dia B — 14h", "/simulacao/revisar-b-14")),
    ),
    "/simulacao/dia-a": (
        "Horários fictícios do Dia A",
        "Depois da preferência pelo dia, o assistente mostra horários "
        "daquele dia em uma enquete.",
        (("09h (exemplo)", "/simulacao/revisar-a-09"),
         ("14h (exemplo)", "/simulacao/revisar-a-14")),
    ),
    "/simulacao/dia-b": (
        "Horários fictícios do Dia B",
        "Exemplo de oferta por dia: nenhum compromisso será criado.",
        (("09h (exemplo)", "/simulacao/revisar-b-09"),
         ("14h (exemplo)", "/simulacao/revisar-b-14")),
    ),
    "/simulacao/hora-09": (
        "Dias fictícios disponíveis às 09h",
        "Depois da preferência pelo horário, uma enquete ilustra a escolha do dia.",
        (("Dia A (exemplo)", "/simulacao/revisar-a-09"),
         ("Dia B (exemplo)", "/simulacao/revisar-b-09")),
    ),
    "/simulacao/hora-14": (
        "Dias fictícios disponíveis às 14h",
        "Demonstração de escolha por horário, sem consultar Google Agenda.",
        (("Dia A (exemplo)", "/simulacao/revisar-a-14"),
         ("Dia B (exemplo)", "/simulacao/revisar-b-14")),
    ),
}

# These are *review* pages, not second-click/confirmation operations.
for _day in ("a", "b"):
    for _hour in ("09", "14"):
        _EXAMPLE[f"/simulacao/revisar-{_day}-{_hour}"] = (
            "Escolha recebida apenas na simulação",
            f"Opção ilustrativa: Dia {_day.upper()}, às {_hour}h. No produto real, "
            "o servidor ainda precisaria reconsultar o calendário autorizado, "
            "detectar conflitos, perguntar pela confirmação explícita e só então "
            "executar uma gravação transacional. NADA DISSO ACONTECE AQUI.",
            (("Ver briefing fictício do profissional", "/simulacao/briefing"),
             ("Recomeçar a demonstração", "/simulacao")),
        )

_EXAMPLE["/simulacao/briefing"] = (
    "Briefing fictício para o profissional",
    "Somente três informações: (1) Motivo da consulta: avaliação inicial "
    "(exemplo inventado); (2) Primeira consulta ou retorno: primeira consulta "
    "(exemplo); (3) Exames: não informados (exemplo). Cadastro, contatos, "
    "observações e histórico ficariam em áreas separadas. "
    "Nenhum atendimento ou agendamento real ocorreu.",
    (("Recomeçar", "/simulacao"),
     ("Como funciona o modelo comercial", "/simulacao/clinica")),
)
_EXAMPLE["/simulacao/clinica"] = (
    "Modelo comercial para clínicas (não é oferta)",
    "Uma assinatura por clínica, compartilhada entre profissionais. "
    "A franquia mensal considera pacientes únicos realmente atendidos pelo "
    "assistente, mesmo que não agendem consulta. Se ultrapassar a franquia, "
    "aplica-se um excedente por paciente, conforme contrato aprovado. "
    "Mensagens e tokens influenciam o custo interno, mas NÃO são cobrados "
    "individualmente do cliente. Nenhum preço foi aprovado nem fatura emitida.",
    (("Voltar ao começo", "/simulacao"),
     ("Ver informações da demonstração", "/")),
)


def _page(path: str, title: str, description: str,
          choices: tuple[tuple[str, str], ...]) -> bytes:
    if (not isinstance(path, str) or path not in _EXAMPLE
            or any(destination not in _EXAMPLE and destination != "/"
                   for _, destination in choices)):
        raise ValueError("Rota da simulação fora da lista autorizada")
    links = "".join(
        f'<li><a href="{escape(dest, quote=True)}">{escape(label)}</a></li>'
        for label, dest in choices
    )
    html = (
        '<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>NEXUS — simulação fictícia</title><link rel="stylesheet" href="/style.css">'
        '<main><p class="badge">SIMULAÇÃO FICTÍCIA — SEM DADOS REAIS</p>'
        f'<h1>{escape(title)}</h1><section><p>{escape(description)}</p>'
        f'<ul>{links}</ul></section>'
        '<p>Somente leitura · Não agenda · Não envia WhatsApp · '
        'Não consulta Google · Não registra contatos · Não gera cobranças</p>'
        '<footer>Exemplo interativo puramente estático, sem sessão e sem dados pessoais.</footer>'
        '</main></html>'
    )
    return html.encode("utf-8")


def build_journey_routes() -> dict[str, tuple[str, bytes]]:
    """Build fixed HTML routes, with no input or mutable backend state."""
    return {path: ("text/html; charset=utf-8",
                   _page(path, title, description, choices))
            for path, (title, description, choices) in _EXAMPLE.items()}


def demo_journey_inventory() -> dict:
    return {
        "routes": tuple(_EXAMPLE),
        "all_static": True,
        "real_calendar_read": False,
        "patient_information_collected": False,
        "messages_sent": 0,
        "bookings_created": 0,
        "billing_activated": False,
        "crm_outreach_sent": False,
    }
