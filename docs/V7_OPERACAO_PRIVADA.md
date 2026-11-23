# V7 — execução privada do reteste

Este procedimento prepara um novo teste solo fictício. Código e testes não
comprovam envio ao celular nem agendamento V7. O evento V6 anterior deve ser
preservado e seu horário ocupado não pode ser oferecido novamente.

## Preparação sem iniciar conversa

1. Usar os serviços Render existentes: terminal privado
   `srv-dbrclc56e07s73b94ceg` e receptor `srv-dbt3p661egvs73fb8q7g`.
   Manter o comando de início do terminal inerte. Não criar serviço ou plano.
2. Aplicar separadamente `migrations/v7_conversation.sql` com a conexão privada
   do proprietário. Isso já foi feito em 17/11/2026; conferir estrutura e
   privilégios antes de qualquer nova execução, sem reaplicar por webhook.
3. Renovar a credencial Meta com as mesmas permissões e o mesmo aplicativo de
   teste. Armazená-la somente no ambiente privado; nunca imprimir ou publicar.
   Em 17/11, a credencial anterior respondeu HTTP 401, código 190/subcódigo 463.
4. Após aprovação específica das permissões da Meta, executar uma vez:

   ```sh
   NEXUS_V7_REVIEWED_UPLOAD_APPROVED=YES python -m scripts.v7_private_media_upload
   ```

   O comando valida os bytes pinados, verifica a linha exclusiva e grava cada
   tentativa antes do upload. Reutiliza somente um registro READY recente com
   o mesmo hash/tamanho. ATTEMPTED, UNKNOWN ou REJECTED exigem reconciliação;
   não apagar/resetar registros para forçar repetição. Não envia mensagens.

5. Publicar o receptor `scripts.v7_meta_host_wsgi:application`, preservando
   `/privacidade`, `/healthz` e o callback Meta existente
   `/webhooks/whatsapp/v6`. A nova montagem encaminha esse callback para a
   triagem V7 somente com `NEXUS_V7_META_INGRESS_ENABLED=YES` e no serviço exato.
   Desabilitar logs HTTP de acesso e de corpo como na configuração anterior.
   Não é preciso alterar a assinatura da conta WhatsApp nem criar outra rota
   na Meta. Com a flag V7 desligada, o receptor V6 continua sendo utilizado.
6. Conferir as credenciais e o consentimento Google privados. A validade deve
   cobrir toda a janela mais a margem exigida; não renovar antes de deixar
   código, mídia e montagem prontos. Conferir a agenda `NEXUS — Testes`, fuso
   America/Sao_Paulo e um horário fictício novo, livre e de 30 minutos.

## Novo run e início explícito

Configurar um run novo com prefixo `nia-v6-v7-`, o destinatário solo já aprovado,
referências de oferta/horário novas e janela de 5–20 minutos. O formato é o de
`SoloPilotConfig`; não reaproveitar o run encerrado nem prolongar sua janela.
Copiar sua ligação exata para `NEXUS_V6_INGRESS_BINDING_JSON` no receptor.
Usar a mesma chave HMAC privada nos dois serviços, nunca a chave proprietária
do banco ou as chaves Google no receptor público.

As flags privadas V6 e V7 devem ser aprovadas explicitamente:
`NEXUS_V6_PRIVATE_PILOT_APPROVED=YES` e
`NEXUS_V7_PRIVATE_PILOT_APPROVED=YES`.

```sh
python -m scripts.v7_private_driver prepare
```

O prepare verifica Meta e Google antes de gravar apenas o run READY e ativar
sua revisão CREATE temporária. V6 encerradas com bookings CONFIRMED podem
permanecer: o código não apaga esses eventos ou históricos. Runs não fechados,
bookings incertos, leases ativos, mensagens incertas V6/V7 e locks OAuth
bloqueiam a preparação. Commit incerto exige leitura de reconciliação.

Somente após recibo `V7_PILOT_READY_COMMIT_ACK_NO_START`, registrar a revisão
numérica retornada em `NEXUS_V6_PILOT_APPROVED_POLICY_REVISION`. Conferir
montagem e configuração dos dois serviços antes do início explícito:

```sh
python -m scripts.v7_private_driver run
```

O driver verifica todos os 11 registros de mídia antes de START. Envia
apresentação, perguntas e áudios por etapas persistidas. Espera as respostas
antes de consultar e oferecer disponibilidade. Mantém seleção e confirmação
separadas, criação/readback e recibo. Resultados desconhecidos encerram o loop
sem retry; o polling das respostas não reenvia mensagens.

## Encerramento

O bloco finally do driver contém o run e desativa somente sua revisão CREATE.
Também há contenção explícita após expiração, sem exigir Google válido:

```sh
python -m scripts.v7_private_driver stop
```

ATTEMPTED/UNKNOWN no outbox V7, efeitos V6 incertos ou lease ativo deixam o run
em HOLD para reconciliação. Política alterada por outro operador não é adotada
nem revogada. O relay do run permanece desligado. Somente resultados conhecidos
permitem CLOSED; histórico, evento anterior e mídia não são apagados.

Depois da conferência, desativar flags e remover ligação/configuração temporária
dos serviços. O driver não altera variáveis do Render. Suspender novamente o
terminal existente. Meta ACCEPTED não substitui confirmação de entrega no
WhatsApp do participante.
