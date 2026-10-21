# NEXUS — Escolha de agenda protegida por profissional e calendário

Data: 21/10/2026. Candidato consolidado de pré-piloto **offline**, PR #25. Este incremento não instala provedores nem lê agendas de clínicas reais.

## Problemas identificados

1. O token de primeira escolha `seal_slot_selection` originalmente vinculava paciente, clínica, vaga, início e fim, mas **não fixava o profissional**. Uma alteração de profissional mantendo o mesmo ID e horário poderia ser aceita em uma segunda leitura.
2. A mesma clínica pode ter várias agendas. Mesmo vinculando o profissional, uma nova leitura de uma **agenda distinta da clínica** com identificador e horário coincidentes ainda poderia ser confundida com a agenda da primeira oferta.

## Correções

### Identidade do profissional

Em `nexus_adaptacao/availability_contract.py`, primeira escolha fictícia passa a usar token assinado **v3**, que incorpora `professional`. A revalidação rejeita IDs de profissional diferentes da opção inicial. Tokens antigos v2 precisam ser emitidos novamente, pois não têm a prova necessária. Esta é uma alteração deliberadamente incompatível, apenas para o sandbox.

### Agenda de origem

Novo módulo `nexus_adaptacao/calendar_bound_selection.py`:

- `seal_calendar_bound_selection`: recebe `CalendarView`, `CalendarSource` (provedor `offline_mock`), clínica, lista de agendas autorizadas, vaga, referência fictícia do paciente e segredo HMAC. Valida a leitura e a origem. Emite uma segunda assinatura que liga o token v3 à identidade do calendário com HMAC por clínica.
- `revalidate_calendar_bound_selection`: exige **uma nova fotografia** da mesma agenda da clínica, com origem atual e autorização não revogada, e verifica as duas assinaturas. Rejeita profissional diferente, horário alterado, clínica diferente, calendário trocado, seleção vencida ou paciente diferente.
- Nenhuma escolha por clique implica agendamento. A confirmação explícita separada e a escrita protegida com verificação Google continuam pendentes.

## Aplicação às cinco frentes

1. **Segurança** — vinculação assinada entre clínica, paciente pseudônimo, calendário, profissional e horário; validação de expiração e negação de dados adulterados.
2. **Agenda, cancelamentos e antecipações** — evita que uma escolha válida seja aplicada à agenda ou ao profissional errado após remarcação. A vaga continua precisando de atualização e confirmação separada; nenhuma alteração de agenda é executada aqui.
3. **Integrações** — contrato de seleção que pode orientar um futuro adaptador Google/Meta. Uma `CalendarSource` declarada como Google é intencionalmente **rejeitada** neste sandbox; não foi verificada credencial OAuth, webhook ou lock de evento real.
4. **Cobrança** — esta verificação não envia mensagens e não conta pacientes faturáveis. Modelo comercial segue **uma assinatura por clínica e paciente distinto efetivamente atendido**, nunca por mensagem ou profissional.
5. **Captação** — demonstração fictícia com rastreabilidade de origem das escolhas, sem alegar atendimento, taxa de conversão, receita ou cliente conquistado.

## Verificações

- `tests/test_signed_slot_professional_binding.py`: 17 testes de escolha vinculada ao profissional.
- `tests/test_calendar_bound_selection.py`: 21 testes da origem por calendário, isolamento de clínica, renovação de revisão, expiração, assinatura adulterada, resposta de outro contato e ausência de ações reais.
- A suíte inteira deve passar no GitHub Actions antes de atualizar o total oficial.

## Limitações explícitas

O token seguro continua **somente ficção**. O `CalendarSource` usado nessas funções é atestado pelo chamador — não valida autoridade do Google. Mesmo uma comparação correta na segunda leitura não garante ausência de concorrência na etapa posterior. Em produção serão necessários: conta Google/Meta de testes própria, autenticação de operadores, associação segura de eventos, leitura por calendário autorizado, escrita condicional e transacional com deduplicação, confirmação do paciente, direitos LGPD e auditoria.

A demonstração no Render, `main` e o projeto NÁUTILOS não foram alterados. Sem envio real, contrato, pagamento ou paciente identificado.
