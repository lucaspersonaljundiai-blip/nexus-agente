# NEXUS — motor de antecipação em cascata (piloto local)

**Estado:** implementado e testado com pacientes fictícios; **NÃO** conecta WhatsApp nem grava no Google Agenda. Nada neste documento autoriza uso clínico em produção. O pacote preserva os módulos e os testes históricos existentes.

## O que foi adicionado

- `nexus_adaptacao/cascade.py`: fila de vagas e eventos de cancelamento/remarcação **persistidos no mesmo SQLite** e na mesma transação que a agenda da clínica. A fila sobrevive a reinício e backup. Uma confirmação pode gerar outra vaga e outra oferta preparada.
- Reavaliação da ocupação a cada ciclo; recusas, expiração de ofertas, conflito e falhas de leitura impedem aceite indevido. Resposta repetida não cria outra reserva nem gera novamente a mesma vaga.
- Prioridade existente preservada: **agendamentos mais próximos primeiro** para tentar antecipá-los e, em seguida, pacientes da lista de espera. Não existe modelo de probabilidade calibrado com dados reais nesta versão.
- Limite de profundidade (padrão 32) e lote de ofertas (padrão 10). Profundidade excessiva exige revisão manual; histórico de causa/profundidade é rastreável em `cascade_events`, `cascade_jobs` e `cascade_offer_lineage`.
- `nexus_adaptacao/scheduling_service.py` e `scheduling_server.py`: endpoints locais autenticados para cancelamento autorizado, consulta da fila, reprocessamento explícito de vaga esgotada e clique/recusa. Confirmação por clique alimenta a cascata automaticamente.
- `nexus_adaptacao/preference_polls.py` + `scheduling_ui/`: dias/horários disponíveis em opções clicáveis (sem precisar digitar), opções por preferência, confirmação e recusa.
- `demo_cascata.py`: encadeamento reproduzível de **1 cancelamento → 2 antecipações → 1 agendamento novo**. Contabiliza antecipação separadamente de novos atendimentos.
- Testes novos: `tests/test_cascade.py`, `tests/test_cascade_api.py`, `tests/test_cascade_stress.py`.

## Executar a demonstração da cascata

Requer **Python 3.11 ou superior** (sem dependências externas para o modo fictício).

```bash
python run_tests.py
python demo_cascata.py --directory ./dados_demo_cascata --output ./resultado_cascata.json
```

Use uma **nova** pasta para repetir a demonstração, pois o sistema não limpa o estado anterior silenciosamente. O programa imprime o relatório JSON com o número exato de cancelamentos, antecipações e novos agendamentos fictícios.

## Abrir interface local (no computador)

```bash
python demo_agenda_duravel.py --directory ./dados_ui_novos --serve --port 8767
```

Abra `http://127.0.0.1:8767/` **no mesmo computador**, cole a credencial temporária exibida **somente no seu terminal** e use o paciente `paciente-demo`. Não compartilhe credenciais, não exponha a porta à internet e não insira dados de pacientes reais.

Há também ações HTTP **restritas ao operador autenticado**, todas no modo fictício:

| Rota POST | Corpo JSON | Efeito |
|---|---|---|
| `/api/begin` | `{"patient":"paciente-demo"}` | Consulta prévia e pergunta sobre preferência |
| `/api/filters` | `{"patient":"paciente-demo","mode":"day"}` (ou `"time"`) | Botões de dias ou horas disponíveis |
| `/api/options` | `{"patient":"paciente-demo","day":"2031-01-11"}` (ou `"time":"10:00"`) | Opções clicáveis da preferência |
| `/api/click` | `{"patient":"paciente-demo","offer_id":"...","option_id":"..."}` | Revalida e confirma **somente no SQLite local**, alimentando cascata |
| `/api/decline` | `{"patient":"paciente-demo","offer_id":"..."}` | Registra recusa e procura novo candidato |
| `/api/cancel` | `{"booking_id":"..."}` | Cancela reserva fictícia explicitamente e cria vaga na fila |
| `/api/cascade` | `{}` | Revalida a fila, expira propostas antigas e prepara próximas opções |
| `/api/retry_vacancy` | `{"slot_id":"..."}` | Reabre vaga esgotada ou indisponível para nova avaliação |

O login do protótipo é um **operador da clínica** com token temporário, **não é um acesso de paciente pronto para produção**. A interface não mostra dados de outros pacientes após o clique.

## Segurança e limites indispensáveis

1. **Oferta preparada não significa mensagem enviada**. Os registros nunca chamam o WhatsApp; o campo `messages_sent` permanece zero. O recebimento da oferta e o consentimento são etapas futuras.
2. O retorno `local_confirmed` **não é uma confirmação no Google**; `google_written=false`, `demo_only=true`. O Google Agenda permanece sem conexão ativa nesta execução.
3. Não há reserva atômica entre este SQLite e o calendário de terceiros. Um motor de escrita Google precisa de autorização, rechecagem de disponibilidade/ETag, prevenção de concorrência distribuída, reconciliação de falhas e execução só em agenda de testes autorizada.
4. A integração real exige autenticação por clínica, profissional e paciente, criptografia, HTTPS, trilha de auditoria atribuída ao operador, retenção e controles LGPD; essa API **não pode ser exposta à internet como está**.
5. O comportamento automático só acontece quando uma ação da API/engine é executada. **Não existe daemon nem sistema hospedado rodando 24h**.
6. A fila conserva uma preparação por vaga de cada vez; candidatos podem ver mais de uma vaga na mesma enquete. O sistema sempre revalida o estado antes do aceite.
7. Limite de **um agendamento ativo por pessoa** nesta demonstração (não é uma política final da clínica). Especialidades e recursos dependem da configuração de cada profissional.
8. O botão que o médico vê e o briefing profissional continuam um fluxo separado no protótipo; dados sensíveis não são incluídos nos registros de fila de vagas. NÁUTILOS não sofreu alterações.

## Próxima fase do Work

1. Executar `python run_tests.py` no pacote recebido e confirmar a regressão.
2. Acessar e auditar o repositório GitHub do NEXUS; **nenhum push foi feito neste ambiente**.
3. Ligar um calendário **separado NEXUS — TESTES**, primeiro somente leitura e depois, apenas sob autorização, escrita protegida e reconciliação.
4. Implementar envio/recebimento de menus clicáveis no provedor de WhatsApp oficial (templates e limitações do canal), assinatura do webhook, idempotência de eventos, opt-in/opt-out e fila de entrega.
5. Autenticação por paciente/profissional e hospedagem segura com monitoramento e restauração, antes de testes com qualquer dado real.
