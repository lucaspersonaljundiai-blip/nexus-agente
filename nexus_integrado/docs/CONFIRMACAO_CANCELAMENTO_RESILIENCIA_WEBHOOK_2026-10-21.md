# NEXUS — Continuação: callbacks sem ambiguidade e cancelamentos recuperáveis

**Data:** 21/10/2026. Alterações **somente offline** no PR consolidado #25 (rascunho), branch `release/nexus-offline-pilot-candidate-20261021`.

## 1. Webhooks assinados de resposta, confirmação e status

A fronteira `integration_envelope.inspect_signed_webhook` já rejeitava chaves repetidas em JSON após autenticação do corpo bruto. Porém, três manipuladores **específicos** de WhatsApp fictício ainda liam suas mensagens assinadas com `json.loads` padrão, que pode escolher o último valor para uma chave duplicada. Isso cria uma interpretação ambígua em `status`, `phone_number_id`, `message_id`, `button_reply` ou outros campos.

**Correção implementada:** os três componentes reutilizam `integration_envelope._reject_duplicate_json_fields`, em qualquer profundidade do JSON, **depois de validar a assinatura** e **antes de abrir a transação de confirmação ou registro**:

- `whatsapp_sandbox.py`: eventos de status do envio;
- `whatsapp_replies.py`: primeiro clique, que só seleciona uma opção;
- `whatsapp_confirmation.py`: segundo clique explícito, vinculado à opção do primeiro clique e ao agendamento protegido.

São **6 novos testes adversariais** distribuídos nos testes existentes. Eles assinam corpos de callback com duas chaves iguais para simular inconsistência de roteamento/estado. Confirma-se que não foram criados intents, escolhas, consultas ou comprovantes. Esta rejeição é um reforço de *fixtures*, não prova de integração Meta autorizada.

## 2. Operação de cancelamento → agenda → custo → seis frentes

O núcleo já incluía `CancelBridge`, `CalendarSaga`, `BookingBridge`, ocupação durável e o verificador de oferta `assess_fictional_patient_offer` com escopo exato. Acrescentada regressão **de integração real entre os módulos offline** em `tests/test_six_fronts_integrated_flow.py`:

1. Cancelamento apenas iniciado (`pending_external`): a vaga **não pode ser ofertada**, embora sua aparência em uma fotografia anterior seja de espaço disponível.
2. Cancelamento concluído e persistido: só pode ser apresentada a **vaga efetivamente recuperada**, não outras opções da mesma agenda.
3. Falha simulada **depois do commit do provedor fictício e antes da confirmação local**: sem publicar vaga ou confirmar consulta prematuramente.
4. Retomada comprovada da saga após a falha: o retorno para a etapa fictícia permite exatamente aquela vaga, sem envio ou cobrança.
5. Custo de mensagem com estado incerto: mesmo com vaga recuperada, a **oferta continua bloqueada** por controle de orçamento.

Os testes preservam a qualificação B2B/consentimento separada, a permissão do operador, a fonte `offline_mock`, o briefing do profissional com três campos e a assinatura de vínculo de lead da clínica.

## 3. Relação com as seis frentes

1. **Segurança**: respostas sem chaves JSON ambíguas, segregação das clínicas e proibição de efeitos indiretos de payload inválido.
2. **Agenda/recuperação**: cancelamento durável e externalidade simulada só liberam vaga depois de comprovados; uma falha no meio não gera anúncio falso.
3. **Integrações**: dois cliques e status de callback exercitam as fronteiras já construídas; sem Google/Meta real.
4. **Cobrança**: evento inválido não movimenta livro de custos ou pacientes faturáveis; custo incerto bloqueia oferta na simulação.
5. **Captação B2B**: vínculos das oportunidades permanecem específicos da clínica e a demonstração depende de consentimento.
6. **Experiência paciente/profissional**: mantém enquetes por preferência e confirmação explícita, com briefing separado em motivo, primeira consulta/retorno e exames/quais.

## Limitações de produção

Os testes não fazem HTTP Meta ou Google, não verificam OAuth real, não autorizam contato, não confirmam consultas externas e não resolvem concorrência distribuída entre Google e SQLite. O sistema **não está pronto para operar com clínicas reais**. Permanecem pendentes os nove controles externos de produção e aprovação humana. A branch `main`, o serviço Render, o NÁUTILOS e os dados reais continuam sem alterações.

**Evidência CI:** consultar o último workflow aprovado do PR #25 após a gravação destas mudanças; não inferir quantidade de testes antes da execução.
