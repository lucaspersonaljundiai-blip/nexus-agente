# NEXUS — respostas interativas assinadas (sandbox offline)

**Etapa incremental posterior à base com 1.231 testes.** Nenhum arquivo anterior de motor foi reescrito. O módulo `nexus_adaptacao/whatsapp_replies.py` recebe somente fixtures sintéticas de botão do WhatsApp, separadas do processador existente de status de entrega.

## Garantias verificadas no protótipo

1. Só aceita evento JSON assinado com HMAC-SHA256 sobre os bytes originais; exatamente uma entrada, mudança e mensagem `button_reply` por lote.
2. Cada menu é vinculado ao ID simulado da mensagem enviada, à clínica, ao número de canal configurado e a **um** remetente fictício explicitamente provisionado. Nunca aceita número de telefone verdadeiro nessa interface.
3. Cada opção tem um ID opaco HMAC derivado do ID da mensagem, da clínica, do canal, da oferta e da vaga. Um botão da oferta A não se transforma em escolha da B.
4. A seleção é gravada em SQLite na mesma transação da revalidação **local**: consentimento vigente, oferta pendente e não expirada, consulta original ainda vinculada, instantâneo da vaga e disponibilidade efetiva local.
5. Reenvios com o mesmo ID retornam `recorded_previously`, sem segunda escolha; reutilizar ID para outro botão é recusado; duas seleções simultâneas disputando a mesma oferta permitem apenas a primeira.
6. Não cria consulta, não altera a agenda externa nem confirma o agendamento. Responde `awaiting_explicit_confirmation` e `needs_revalidation=true` para que o fluxo protegido revalide **novamente** a agenda externa e obtenha confirmação explícita antes de qualquer gravação real.
7. A pausa operacional bloqueia novos cliques; perfis sem consentimento, clínica trocada, canal errado, horário vencido e contextos desconhecidos falham fechados. SQLite armazena apenas identificadores pseudônimos de teste e digest do remetente, não nomes, telefones ou informações clínicas.

## Limite importante

**A verificação realizada no clique é somente da agenda SQLite fictícia**. Google Agenda não é reconsultado por este módulo e `WhatsAppReplySandbox` não é um serviço de produção. Sua inclusão não permite implantar nem atender pacientes reais. Falta orquestrar a confirmação de dois cliques (escolha + confirmação), revalidar o Google, executar as sagas protegidas existentes e somente então comunicar a confirmação. Não atribuir agendamento confirmado à mensagem `awaiting_explicit_confirmation`.

## Testes e execução

Dentro de `nexus_integrado`:

```bash
python -m unittest discover -s tests -p 'test_whatsapp_replies.py' -q
python -m unittest discover -s tests -p 'test_whatsapp_sandbox.py' -q
python demo_whatsapp_replies.py
```

O teste `tests/test_whatsapp_sandbox.py` corrigiu apenas uma asserção flaky preexistente que trocava o último caractere de assinatura por `0` (sem garantir alteração quando já terminava em `0`). Não houve alteração no validador real.

## Dependências para produção

Webhook HTTPS verificado com chave real gerenciada fora do SQLite; autenticação e vinculação forte do remetente ao paciente real consentido; privacidade/LGPD; persistência protegida com retenção/eliminação; filas duráveis e deduplicação global; limitação de taxa e observabilidade; integração oficial do WhatsApp com templates aprovados e API compatível; Google Calendar por clínica com janela de atualização adequada; duplo consentimento e confirmação; revisão de incidentes. Segredos/identificadores de teste deste projeto **não** devem ser usados externamente.
