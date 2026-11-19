# NIA — imagem nas mensagens do fluxo V8

Atualização de 19/11/2026 para o pedido de Lucas de incluir a imagem da NIA nas
mensagens do WhatsApp. Código publicado: `bfab8468fa2615976a70b9ea175cb40872a02731`.
Implementação inicial: `be7ea34287821f0b62237a686922bee710f98f58`.

## Comportamento

A imagem de apresentação já aprovada acompanha cada novo plano de mensagem da
sessão V8 ativa. Cada resposta utiliza um único POST de mensagem no WhatsApp.

| Mensagem | Apresentação |
|---|---|
| Retomada do atendimento | Imagem com legenda |
| Oferta de horários | Imagem no cabeçalho, texto e botões |
| Revisão da escolha pelo paciente | Imagem no cabeçalho, texto e botões |
| Aviso de espera por aprovação | Imagem com legenda |
| Revisão pelo profissional de teste | Imagem no cabeçalho, texto e botões |
| Consulta de novos horários | Imagem no cabeçalho, texto e botão |
| Confirmação do agendamento | Imagem com legenda |
| Consulta de status | Imagem com legenda |

O corpo, os rótulos dos papéis, as ações, os tokens e os prazos permanecem os
mesmos. O escopo é o atendimento solo V8 em texto, no número de teste existente.

## Imagem utilizada

PNG RGB original, 1536 × 1024, 1.921.134 bytes. SHA-256:

```text
b3ed3012891ccb0f6c926a961a4b53139818826a1f086ae73deeb2e925a2a1b1
```

O registro `READY` existente é selecionado pelo número empresarial, hash e
tamanho. O preflight real de 19/11 às 20h14min55s de Brasília confirmou a mesma
imagem na Meta. A validade conservadora do registro termina em
16/12/2026 às 15h45min45s de Brasília. Nenhuma nova imagem foi criada ou carregada.

Antes de cada novo envio com imagem, `SessionImageAuthority` verifica novamente
o registro e os metadados na Graph API. O GET exige o mesmo número empresarial,
ID, MIME, tamanho e hash; bloqueia redirecionamentos e limita a resposta. O
endereço temporário de download não é seguido nem registrado.

## Persistência e compatibilidade

O worker busca a chave semântica antes de selecionar uma apresentação nova.
Planos já persistidos conservam seu formato; recibos `ACCEPTED` não geram outro
envio. A ativação não acrescenta fotos retroativamente às mensagens antigas.

Cada plano novo com imagem grava um evento `MESSAGE_PRESENTATION` na mesma
transação da outbox. O HMAC inclui sessão, chave, descriptor, payload, ações e
prazo. Uma falha na gravação do evento desfaz também o novo plano. O descriptor
contém versão, hash da imagem, ID da mídia e validade original.

A apresentação histórica é reconstruída a partir desse registro e do selo.
A expiração atual da imagem não apaga seleção, confirmação ou aprovação já
recebidas. As três ações continuam sendo eventos assinados distintos. A
verificação de mídia para envio acontece depois da checagem da linha e antes
do único POST, sem tentativa automática adicional ou substituição por texto.

Nenhuma migração, concessão de acesso, regra de calendário, prazo do intake ou
registro operacional antigo foi alterado. A infraestrutura existente é mantida.

A leitura comum de recibos conserva o acesso original do receiver. A leitura
dos metadados de apresentação exige `with_presentation=True` e as permissões de
owner existentes. O worker solicita essa leitura explicitamente. O receiver
não recebe permissão de leitura do histórico de apresentações.

## Validação

- **141 testes locais aprovados**, incluindo protocolo, apresentação, worker,
  evidência, mídia, transporte, armazenamento puro e receiver.
- **20 casos canônicos legados** comparados com a versão anterior: payload,
  ações, chaves, tokens e prazos idênticos.
- Revisão independente concluída; o caso de expiração da mídia durante a
  verificação da linha foi reproduzido com fixtures, corrigido e testado.
- A primeira rodada PostgreSQL executou **32 casos** em **323,796 segundos**:
  31 passaram e o caso de acesso do receiver teve `session_read_unavailable`.
  A rodada não havia configurado a conexão de teste específica do receiver.
- O caso foi repetido isoladamente, no mesmo código, com as duas conexões
  existentes configuradas para `v7_disposable`: **1 teste aprovado**, zero
  skips, em **5,660 segundos**. A causa exata da leitura indisponível na
  primeira rodada não foi atestada pelo traceback resumido.
- O ajuste posterior explicitou o contrato de leitura do owner e acrescentou
  a verificação de que o receiver lê o recibo comum e não lê a apresentação.
  No código final `bfab846`, o gate focado executou **7 testes aprovados**, zero
  falhas, erros ou skips, em **157,218 segundos**: acesso do receiver, três
  casos de persistência da apresentação e três fluxos completos de integração.

Os testes PostgreSQL são restritos a `v7_disposable`, validando o nome do banco
antes de executar as fixtures. Seus provedores de WhatsApp e Calendar são
sintéticos e não enviam mensagens nem criam eventos reais. As contagens das
rodadas não devem ser somadas como se fossem casos todos distintos.

## Implantação

Worker e receiver foram publicados com o código acima. Após o gate no banco
descartável, a opção `NEXUS_V8_SESSION_IMAGE_ENABLED=YES` foi configurada somente
no worker às 20h40min58s de Brasília, preservando todas as demais variáveis.
Essa atualização iniciou o deploy `dep-dbvoi2n40ujc73ckqe4g`. Os dados finais de
ativação foram conferidos no serviço e no banco operacional:

- Worker com imagem ativada: **live às 20h41min34s de Brasília**, instância
  `f8zcq`, código `bfab846`.
- Receiver no mesmo código: **live às 20h36min36s**,
  deploy `dep-dbvofmu1egvs738f3h3g`.
- Supervisor anterior encerrado às **20h43min34s**. A trava de sessão
  preservou a exclusão de envios durante a troca de instâncias.
- Auditoria final às **20h43min34s**: opção ativa, autoridade de imagem
  compartilhada entre planejador e transporte, imagem verificada por GET e os
  sete arquivos de código conferidos por SHA-256.
- Uma renderização pura no serviço produziu `type=image` com a mesma legenda
  da confirmação existente. Essa conferência não executou envio.

Antes da atualização, a sessão real estava em `BOOKED`, geração 1, revisão 10,
com sete recibos aceitos e uma única confirmação. O hash do conjunto de recibos
foi registrado para comparação após a ativação:

```text
76c178fc83ad7b399826f606fe277f86cc812532fdea068d4ee707b01fd5e392
```

A apresentação no celular será observável na próxima mensagem real recebida
do usuário, por exemplo `status`. A revisão não fabrica mensagens recebidas e
não repete o aviso de um agendamento já confirmado.

Após a ativação, o hash do histórico continuou idêntico. A sessão permaneceu
`BOOKED`, geração 1, revisão 10, com sete mensagens aceitas, uma confirmação,
o mesmo evento de agendamento e todas as etapas de execução da agenda fechadas.
Não havia ainda mensagem V8 com imagem registrada nessa conferência.

Evidência estruturada: [auditoria JSON](evidence/NEXUS_V8_imagem_20261119.json).

![Ativação e histórico conferidos no serviço](evidence/NEXUS_V8_imagem_20261119.jpg)

## Referências de formato

- [Meta — mensagens de imagem](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/image-messages)
- [Meta — mensagens com botões de resposta](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/interactive-reply-buttons-messages)
- [Meta — metadados e validade de mídia](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-phone-numbers/media)
