# Assistente NEXUS — confirmação em duas fases (protótipo OFFLINE)

Esta etapa conecta **o motor `DurableAgenda`**, a **fila de solicitações de confirmação** e a **saga de calendário fictício**. É um caminho de demonstração com dados inventados, sem OAuth, sem Google Agenda real, sem WhatsApp e sem envio de mensagens.

## Prioridade de segurança

O clique no horário NÃO cria imediatamente uma consulta confirmada. A sequência protegida é:

1. **`requested` (solicitada):** o paciente escolheu uma opção válida. Ainda **não** há reserva e o horário pode mudar.
2. **`pending_external` (reserva local pendente):** o serviço checa novamente disponibilidade e salva um bloqueio provisório no próprio estado da clínica. Este bloqueio é preservado mesmo quando os bloqueios importados de uma agenda externa são atualizados. Não há consulta confirmada ainda.
3. **`confirmed` (confirmada apenas no mock):** a saga criou o evento no **SQLiteMockCalendar**, releu seu estado e o motor local finalizou o agendamento em uma transação, removendo o bloqueio provisório.
4. **`review_required` (revisão humana):** divergência, rejeição do calendário ou falha da finalização local. O bloqueio provisório fica retido; **não liberar a vaga nem comunicar confirmação automaticamente**.

A saga preserva identidade imutável por solicitação e usa a mesma chave em todas as retentativas. Reiniciar o processo entre a gravação externa e o commit local não duplica a consulta *no provedor fictício*. Uma atualização inesperada no calendário força revisão.

## Limites explícitos

- **Somente marcações novas** são admitidas neste mecanismo. Antecipações exigem coordenação de dois compromissos externos (novo horário e horário anterior) e estão bloqueadas aqui. O algoritmo de cascata existente permanece um protótipo local separado.
- `SchedulingService` inclui as ações **somente quando recebe `confirmation_bridge` explicitamente**: `confirm_request`, `confirm_reserve`, `confirm_finish`, `confirm_status`, `confirm_recover`. Precisam de identidade autenticada do tipo `operator`/`clinic_admin`, vinculada à mesma clínica. Essas ações **não foram adicionadas à API HTTP**.
- A rota antiga `/api/click` continua a operar exclusivamente como **simulação local**, sem prova de confirmação externa. **Não publicar nenhuma dessas interfaces como agendamento de produção.**
- O mock oferece atomicidade/idempotência que a API real do Google pode não fornecer nos mesmos termos. Uma releitura do calendário externo não é uma transação compartilhada com o SQLite. A integração real precisa de revalidação, autenticação, escopo por clínica, agenda de teste separada, políticas de reconciliação/compensação e aprovação explícita antes de gravar.
- O fluxo de revisão humana **não contém resolução automática**, intencionalmente: tentativas de compensação sem contexto poderiam piorar o conflito. Não há envios de WhatsApp nem operação contínua.
- Todos os IDs e pacientes de exemplo são fictícios; não inserir dados de saúde no banco de testes.

## Execução

Na pasta `nexus_integrado`, Python 3.11+:

```bash
python run_tests.py
python -m unittest discover -s tests -p test_booking_bridge.py -q
python demo_booking_bridge.py
```

Os novos testes cobrem: solicitação antes da reserva, bloqueio de vaga, expiração, mudança de agenda, retomada após reinício em cinco pontos de interrupção, concorrência, isolamento entre clínicas, migração do estado antigo, integridade de bloqueios e autorização na camada de serviço.

## Próximo passo recomendado ao Work

Implantar somente em **ambiente controlado**: mapear novos status para interface, unificar origem autoritativa dos bloqueios, desenhar operação de remarcação externa em duas fases, auditoria de LGPD, testes de contingência com API real em calendário reservado de testes e revisão de segurança. A prova local **não equivale** a sistema pronto para clínica.
