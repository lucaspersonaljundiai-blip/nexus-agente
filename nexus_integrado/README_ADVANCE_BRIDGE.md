# Assistente NEXUS — Antecipação protegida e cascata (100% fictício)

**Esta versão é um protótipo local e não é adequada para pacientes reais.** O calendário é um SQLiteMockCalendar, não o Google Agenda. Nenhuma mensagem é enviada. Todos os pacientes e profissionais do exemplo são fictícios.

## Mudança principal

`nexus_adaptacao/advance_bridge.py` integra uma antecipação à mesma saga de calendário fictício que protege novos agendamentos:

1. A consulta **original permanece ocupando sua vaga local**, e o destino recebe um **bloqueio provisório local**, gravados no SQLite.
2. O NEXUS exige **vínculo explícito**, criado por um novo agendamento já confirmado no caminho protegido (`BookingBridge`), com um evento concreto da saga/mirror; não aceita consultas importadas, desconhecidas ou editadas sem vínculo.
3. Revalida status, consentimento para contato, horário, duração e correspondência entre evento externo/mirror/local. Só admite antecipação para horário anterior, mantendo **mesmo profissional, unidade e serviço**.
4. O provedor fictício altera **um mesmo evento** (`move`) com versão e idempotência, evitando criar dois eventos enquanto tenta eliminar o antigo.
5. Só após o recebimento e a releitura do resultado externo, o motor confirma a mudança local, remove o bloqueio e registra **a vaga antiga na fila de cascata, atomicamente com a remarcação local**.
6. Se cair a conexão, o processo pode retomar pela mesma identidade. Dúvida ou divergência entram em `review_required`, mantendo a vaga reservada e a consulta original no estado local, **sem afirmar confirmação**.

Atenção: o evento é movido no mock *antes* da mudança local. Durante uma interrupção, o externo e o local podem divergir; a agenda antiga não é liberada para ofertas **pelo NEXUS** até a conclusão local. Isso **não impede que outros sistemas ou pessoas marquem o horário no calendário externo**. A integração real ainda necessita consultar a API autoritativa imediatamente antes das ofertas, controlar compensação/conciliação e fazer auditoria operacional.

## Segurança

- Usar `AdvanceBridge` explicitamente; ele aceita somente `CalendarSaga` + `SQLiteMockCalendar` exatos, sem Google OAuth.
- `SchedulingService(..., advance_bridge=bridge)` expõe internamente `advance_reserve`, `advance_finish`, `advance_status` e `advance_recover` somente para perfis `operator`/`clinic_admin` na mesma clínica. **Nenhuma rota HTTP foi criada**.
- Quando qualquer ponte protegida é fornecida ao `SchedulingService`, os comandos antigos `click` e `cancel`, que mudam apenas a agenda local, **são recusados**. Cancelamentos protegidos ainda precisam de uma implementação própria.
- Pedidos em conflito, consultas sem prova de vínculo, eventos divergentes, versões antigas e falta de consentimento são recusados ou exigem revisão humana. **Nenhuma compensação automática** é feita em caso incerto.
- A integridade agora checa bloqueios de antecipações pendentes/revisão; o módulo novo não armazena nome, telefone, exames nem diagnóstico.
- O mecanismo de cascata prepara propostas localmente; não envia WhatsApp nem atualiza calendários reais.

## Como testar no computador (Python 3.11+)

Na pasta `nexus_integrado`:

```bash
python run_tests.py
python -m unittest discover -s tests -p test_advance_bridge.py -q
python demo_advance_bridge.py
```

A demonstração executa duas antecipações encadeadas e um encaixe novo, verificando integridade e contabilidade. O resultado também está no JSON `NEXUS_Demonstracao_Antecipacao_2026-10-20.json` anexado fora do pacote.

## Limites antes de vender ou instalar

Faltam a API real do Google em modo autorizado, o mecanismo de cancelamento protegido, disponibilidade autoritativa com revalidação antes das ofertas, segurança web (OAuth/OIDC, segregação por clínica, HTTPS, LGPD e auditoria de dados sensíveis), transporte WhatsApp consentido, hospedagem, observabilidade e teste piloto supervisionado. A atomicidade da simulação **não equivale** a uma transação distribuída com o Google Agenda.

**Não habilitar automação de produção com este pacote.**
