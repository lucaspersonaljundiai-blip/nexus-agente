# NEXUS — Origem comprovada de vaga recuperada (sandbox)

Data: 21/10/2026. Continuidade das cinco frentes, vinculada à base testada do PR #22.

## Correção

O pré-validador de ofertas fictícias `assess_fictional_patient_offer` **não admite mais** que a mera string `request_kind='cancelled_slot'` indique cancelamento comprovado.

É obrigatório fornecer uma instância legítima de `CancelBridge` pertencente à **mesma clínica** e o identificador de uma solicitação já registrada no livro local durável. O programa executa leitura real do SQLite de teste em `CancelBridge.status`. Somente estado `confirmed`, com `booking_id` e `freed_slot_id`, supera a primeira barreira.

Depois, ainda exige que a vaga:

- conste da fotografia fictícia da agenda;
- corresponda exatamente a **profissional, início e fim** do slot registrado no motor local;
- continue fisicamente disponível conforme `CascadeEngine._physical_status`: não preenchida por outro agendamento, no futuro e liberada pelas regras existentes.

Se uma etapa falha, nenhuma enquete é exibida. Mesmo quando a validação passa, **nenhuma mensagem é enviada, nenhuma vaga é segurada e nenhuma consulta é confirmada**; o clique continuará exigindo reconsulta e confirmação separadas.

## Cinco frentes

1. Segurança: prova local em vez de campo textual, proteção entre clínicas, bloqueio de falsa vaga e tentativa de duplicação.
2. Agenda: impede que cancelamento pendente, em revisão ou já preenchido seja anunciado como vaga recém-liberada.
3. Integrações: representa apenas o diário do **provedor fictício**, não cancelamento real no Google; exige futura conciliação com OAuth e estado externo.
4. Custos: verifica orçamento interno antes de exibir menu e não registra nem libera mensagens do assistente sem prova de envio; nenhuma cobrança é efetuada.
5. Captação: uma demonstração comercial pode explicar a recuperação de cancelamentos sem falsear histórico de operações ou pacientes reais.

## Testes

`tests/test_confirmed_vacancy_preflight.py`: cancelamento pendente, confirmado, ID inexistente, prova inventada, clínica diferente, horário/profissional divergente, vaga recolocada, falta de permissão e inexistência de faturamento. Atualizado `test_five_fronts_operational_gate.py` para reprovar cancelamento sem prova.

### Limitações

`CancelBridge` e `SQLiteMockCalendar` só representam eventos locais **fictícios**. A checagem não trava a vaga entre a leitura e um eventual clique, portanto não é autorização de envio ou agendamento. O gateway real deverá revalidar Google no instante de confirmação, adquirir bloqueio transacional e usar a segunda confirmação do paciente.

Sem pacientes reais, sem mudanças no Render ou NÁUTILOS e sem merge automático na `main`.
