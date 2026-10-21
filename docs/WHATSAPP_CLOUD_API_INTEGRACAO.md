# Assistente NEXUS — Integração WhatsApp Cloud API (Meta)

**Escopo exclusivo desta etapa:** canal WhatsApp Business oficial. A automação de conversas reais **não foi ativada**. Nenhuma conta Meta foi conectada, nenhum token foi obtido, nenhum destinatário real foi contatado e nenhum endpoint HTTP foi publicado.

## 1. Partes construídas e verificadas

- `meta_webhook_handshake.py`: autenticação da requisição GET de confirmação da assinatura.
- `integration_envelope.py` e `meta_webhook_http_contract.py`: HMAC-SHA256 sobre o corpo bruto do POST, identificação do canal/clínica e falha segura sem confirmar o webhook ao provedor.
- `meta_mock_durable_inbox.py` e `meta_loopback_http_sandbox.py`: fila de testes **somente com eventos sintéticos**, sem dados reais nem publicação.
- `channel_presentation.py`: validação de opções, navegação e segundo clique para escolher horário.
- **Novo:** `meta_cloud_interactive_draft.py`: preparação de payloads oficiais de botões e listas para `POST https://graph.facebook.com/{version}/{phone-number-id}/messages`, sem HTTP. Valida destinatário, escopo da clínica, confirmação explícita de consentimento fornecida pelo chamador, janela recente de mensagem verificada e limites dos componentes interativos. Decodifica resposta de aceitação do provedor sem confundi-la com entrega.
- **Novo:** `meta_cloud_inbound_preview.py`: prévia somente em memória de mensagens `text` e respostas `button_reply`/`list_reply`, obrigatoriamente assinadas; rejeita misturas de status, eventos desconhecidos e lotes não previstos. **Nunca responde ACK, armazena dados, reserva horários ou envia respostas.**

Os dois últimos módulos são contratos de integração preparados para serem ligados à camada durável **somente após revisão**. O atributo `contact_authorized=True` ou `last_verified_inbound_at` passado pelo chamador **não prova** consentimento real nem origem da mensagem: essa prova depende de registro confiável em uma futura fila segura.

## 2. Requisitos oficiais para conectar uma clínica

1. Criar ou utilizar uma **Meta Business Portfolio** e **WhatsApp Business Account (WABA)** sob responsabilidade da clínica; obter app da Meta com o produto WhatsApp.
2. Confirmar, com o responsável, o **número comercial**, a propriedade/uso autorizado, a identidade da clínica e como os pacientes consentirão em ser contatados.
3. Obter identificadores `WABA_ID` e `PHONE_NUMBER_ID`; registrar o telefone conforme o fluxo oficial, incluindo a proteção de duas etapas quando requerida.
4. Criar credencial adequada com permissão `whatsapp_business_messaging`, usando armazenamento seguro de segredos — nunca no repositório, em capturas públicas ou nesta conversa.
5. Disponibilizar um callback HTTPS de produção isolado por clínica, configurar no painel Meta o `VERIFY_TOKEN` e habilitar a assinatura dos eventos `messages` da WABA.
6. Guardar **APP_SECRET** separadamente do token de verificação. Validar `X-Hub-Signature-256` em cada POST antes de interpretar seu corpo.
7. Implantar uma fila **criptografada, durável, com controle de acesso, retenção, exclusão, deduplicação e auditoria**, apta a receber dados pessoais reais; só retornar sucesso à Meta **depois** que o evento validado estiver preservado.
8. Implementar envio supervisionado com trava durável de intenção, antifraude de destinatário, limitação por clínica, prevenção de duplicidade, tratamento de timeout como **resultado incerto**, correlação do `wamid` e webhooks de status.
9. Fora da janela de atendimento ao cliente, usar **modelos de mensagem aprovados pela Meta**, não texto/botões livres. Aplicar regras de opt-in, opt-out, privacidade e LGPD antes de enviar.
10. Realizar teste com **telefone/número de teste e destinatários expressamente autorizados**, sem pacientes. Antes disso, obter aprovação para custos, pois a Meta pode cobrar conforme o tipo de mensagem e a configuração da conta.

## 3. Fatos importantes de protocolo

- Endpoint de mensagens: `POST /{PHONE_NUMBER_ID}/messages` da **Graph API oficial da Meta**.
- Payload interativo de botão: `type=interactive`, `interactive.type=button`, `action.buttons[]` com `type=reply` e `reply{id,title}`. Até três botões por mensagem.
- Payload interativo de lista: `interactive.type=list`, `action.button` e `sections[].rows[].{id,title}`; limitar as linhas oferecidas a dez por mensagem.
- O `wamid` retornado indica **aceitação pela plataforma**, não entrega, leitura nem marcação de consulta. Status de entrega chegam por webhook.
- Receber uma resposta não autoriza agendar: vincular remetente autenticado + mensagem de oferta + opção específica; rever disponibilidade; pedir confirmação explícita separada.

## 4. O que NÃO foi feito

Nenhuma chamada de envio a `graph.facebook.com`, login no painel da Meta, criação de WABA, cobrança, alteração no Render, callback público ou recebimento de mensagem de paciente real. Não é correto afirmar que a conexão com o WhatsApp esteja ativa apenas porque o código cria payloads oficiais.

O próximo marco técnico bloqueador é construir e revisar a **fila criptografada durável de entrada real** e a ligação segura com o identificador do paciente. O marco operacional é a **autorização da clínica e configuração manual da conta Meta**. Até esses requisitos serem concluídos, o NEXUS permanece em testes sem envios reais.

## Fontes oficiais

- Meta / WhatsApp Business Platform: https://whatsappbusiness.com/developers/developer-hub/
- Coleção oficial da Meta no Postman, Mensagens: https://www.postman.com/meta/whatsapp-business-platform/folder/o48mro7/messages
- Coleção oficial da Meta no Postman, Webhooks: https://www.postman.com/meta/whatsapp-business-platform/folder/lboq68h/webhooks


## 5. Fila pré-produção criptografada

A versão desenvolvida na branch inclui `meta_encrypted_preproduction_inbox.py`, com armazenamento local de eventos **fictícios no formato Meta** usando AES-256-GCM (chaves externas ao SQLite) e índices de deduplicação HMAC-SHA256 por clínica. Suporta mensagens de entrada e status de entrega, transação atômica de lotes, retenção limitada e expiração explícita. Em caso de repetição conflitante de identidade, rejeita o lote inteiro e preserva o registro anterior.

**Limites cruciais:** a fila não está conectada a HTTPS real; seu resultado contém `provider_ack_allowed=false` e não autoriza retornar sucesso à Meta. Não há leitor autorizado de mensagens reais, gestão de chaves por KMS, rotação, recuperação de desastres, rastreio confiável de consentimento ou worker real de envio. O módulo só pode ser exercitado com eventos sintéticos até revisão de segurança, autorização do responsável e validação LGPD.

Foram acrescentados 24 testes adversariais em `test_meta_encrypted_preproduction_inbox_20261021.py`: HMAC, texto cifrado, repetição idempotente, conflito, rollback transacional, concorrência, status, isolamento por clínica, mensagens falsas, expiração e configuração de chaves. **GitHub Actions #280: 3.048 testes aprovados, 0 falhas.**

## 6. Próximos dados públicos da conta Meta

No painel do seu aplicativo em [Meta for Developers](https://developers.facebook.com/apps/), encontre a área WhatsApp (frequentemente chamada *API Setup* ou *Configuração da API*). Localize apenas:

- **WhatsApp Business Account ID (WABA ID):** identifica a conta comercial para assinatura de webhooks.
- **Phone Number ID:** identifica o número da clínica usado pela API de mensagens.

Esses são **identificadores**, não senhas. Não envie aqui o *App Secret*, o token de acesso ou outros segredos. Os segredos devem ser provisionados diretamente em variáveis de ambiente protegidas após aprovação explícita da ativação.

Se o aplicativo Meta ainda não tiver o produto/caso de uso WhatsApp habilitado, isso é uma etapa de configuração da conta existente — não exige criar outra conta de desenvolvedor.


## 7. Contrato de webhook e vínculo de conta existente

**Recepção fim a fim somente em pré-produção.** O módulo `meta_preproduction_ingress_contract.py` exercita o handshake GET e a sequência POST assinado → validação HMAC → roteamento por clínica → gravação durável AES-256-GCM via `meta_encrypted_preproduction_inbox.py`. O resultado POST **sempre bloqueia ACK de sucesso à Meta**, mesmo após a gravação local: retorna `http_status=503` e `provider_post_ack_authorized=false` porque ainda faltam o consumidor com controle de acesso, KMS, tratamento de resultados incertos e revisão de produção. **Não disponibilizar esse contrato como endpoint público.** O handshake GET também é só um ensaio interno até que haja hospedagem/HTTPS real. Foram acrescentados 20 testes para validação de rota/HTTPS, assinatura, duplicação, isolamento e indisponibilidade do banco. GitHub Actions #283: 3.068 testes aprovados.

**Vinculação sem criar outra conta Meta.** O módulo `meta_account_binding_preflight.py` recebe identificadores *não secretos* para um cadastro estrutural: `app_id`, `waba_id`, `phone_number_id`, `graph_version` e `https_callback_url` para cada `clinic_id`. Rejeita IDs malformados, callback não HTTPS ou fora da rota esperada, configuração em que duas clínicas compartilham o mesmo Phone Number ID e dois callbacks diferentes para o mesmo aplicativo Meta. Permite compartilhar a mesma conta WABA entre clínicas **somente quando cada clínica possui um Phone Number ID próprio**. Os vínculos podem existir na mesma conta de desenvolvedor Meta que já esteja aberta.

A validação de forma **não comprova** titularidade, autorização, conexão efetiva, assinatura do WABA, DNS público ou TLS válido. As URLs geradas são referências da API oficial Meta, **não chamadas reais**:
- `GET /{WABA-ID}/phone_numbers` — conferir o ID de número;
- `POST /{WABA-ID}/subscribed_apps` — assinar o aplicativo na WABA (não executar sem autorização);
- `POST /{PHONE_NUMBER_ID}/messages` — enviar mensagens (não executar sem autorização).

A ativação precisa de App Secret e token com permissões adequadas no gerenciador de segredos (não no GitHub e não em chat), HTTPS confiável, consentimento, autorização de cobrança, número comercial escolhido e ensaio com contatos fictícios autorizados. Quando qualquer propriedade estiver em dúvida, **não enviar nem confirmar webhooks**.


## 8. Recuperação de mensagens após falha — trabalhador criptografado

O módulo `meta_encrypted_preview_worker.py` complementa a fila durável criptografada de pré-produção, **apenas para eventos fictícios**. Um trabalhador local pode reservar um evento com token aleatório de uso único, verificar sua integridade AES-256-GCM e classificar seu tipo **sem revelar nome, telefone, conteúdo de mensagem ou informação clínica ao chamador**. Após a leitura, o evento é marcado como `review_required` — não como atendimento concluído.

- **Concorrência:** um evento não pode ser reservado simultaneamente por dois trabalhadores; o controle é realizado em transação SQLite `BEGIN IMMEDIATE`.
- **Reinício/timeout:** qualquer reserva expirada passa a revisão obrigatória; o token de processamento antigo não pode concluir uma ação nem reativar o evento automaticamente.
- **Integridade:** falha na autenticação AES-GCM, chave trocada ou envelope inválido é registrada com motivo técnico genérico, sem incluir dados pessoais.
- **Multi-clínica:** cada reserva é vinculada à clínica previamente configurada; não permite consultar o conteúdo de outra clínica.
- **Retenção:** `WhatsAppEncryptedIngress.expire` foi alterado para **recusar apagar eventos vencidos ainda sem fluxo de resolução e eliminação aprovado**. Isso evita perda operacional, mas **não implementa uma política de descarte compatível com produção/LGPD**. É necessário um fluxo de eliminação autorizado e auditável, incluindo backups, antes de ativar dados reais.

O trabalhador não tem acesso à API de envio, não gera respostas automáticas, não confirma agendamentos e **nunca autoriza ACK ao webhook Meta**. Até haver autenticação real dos workers, gestão de chaves por KMS, reconciliação de mensagens e política de retenção operacional, continua restrito ao laboratório offline.

Foram adicionados **24 testes** em `test_meta_encrypted_preview_worker_20261021.py` (repetição, token antigo, restart, concorrência, adulteração de ciphertext, chave inválida, multi-clínica e revisão obrigatória). O teste de retenção antigo foi atualizado para a política de não apagar evidência não resolvida. GitHub Actions **#290: 3.107 testes aprovados, 0 falhas**.

### Critérios para ativação futura

Antes de conectar seu WhatsApp Business real: identificar aplicativo/WABA/Phone Number ID na conta Meta existente, configurar segredos fora do repositório, verificar callback público HTTPS, implantar e auditar fila criptografada com KMS, preparar consumidor autorizado e confirmar regras de opt-in, templates e cobrança. Toda operação que possa enviar mensagens ou consumir crédito pago exige autorização antes de habilitar.


## 9. Permissões por clínica e por evento para trabalhadores offline

O protótipo `meta_offline_worker_authorization.py` introduz um **registro durável de permissões temporárias** para a fase de triagem das mensagens criptografadas. Ele atende somente a testes locais; não é servidor de autenticação de produção.

A `OfflineMetaWorkerPermitAuthority` recebe, por configuração privada, uma chave de 32 bytes **diferente** da chave de criptografia e da chave de índice da fila, além da lista explícita de trabalhadores fictícios autorizados a cada clínica. O método `issue_test_permit` é **somente para preparação confiável de testes**, sem rota HTTP ou permissão para clientes finais. Antes de autorizar a operação, confere a clínica e a identidade da lista permitida. A autorização contém token aleatório e prazo curto (10 a 300 segundos). O banco SQLite guarda somente o **HMAC-SHA256 do token**, escopo e data, jamais a autorização em texto aberto.

Existem somente dois escopos:

1. `claim_preview`: reservar para triagem um evento criptografado na própria clínica.
2. `inspect_preview`: analisar exatamente **um** evento já reservado, identificado por referência HMAC de 64 caracteres.

O objeto `AuthorizedOfflineMetaPreview` exige e consome uma permissão **nova para cada operação**, de maneira transacional. Uma permissão não pode ser reutilizada, transferida a outra clínica, elevada de escopo, transferida a outro evento nem utilizada depois de vencer. Tokens antigos da própria reserva de processamento permanecem inválidos após falha e recuperação. Qualquer verificação concluída continua sendo **apenas triagem**, com revisão humana obrigatória. Não envia WhatsApp, não registra consulta e não responde 200 ao webhook da Meta.

**Limite de segurança:** como a emissão `issue_test_permit` pertence ao laboratório, ela **não autentica um operador real**. Essa interface e o `EncryptedMetaPreviewWorker` de baixo nível **não devem ser publicados como API** nem usados por clientes. Para produção ainda será preciso emitir permissões exclusivamente em serviço interno autenticado por mTLS ou identidade gerenciada, com contas separadas, auditoria protegida, KMS e acesso mínimo por clínica.

Foram adicionados **24 testes** em `test_meta_offline_worker_authorization_20261021.py`: trabalhador não listado, clínica incorreta, vínculo exato ao evento, formato/expiração da autorização, adulteração, reinício, consumo único concorrente e ausência de efeitos reais. GitHub Actions **#293, run 39690247037: 3.131 testes aprovados, zero falhas**.


## 10. Identidade de serviço assinada e janela de atendimento derivada

Esta etapa acrescenta **dois contratos internos de pré-produção**, sem conexão real à Meta, envio de mensagem ou autorização para produção.

### Identidade do trabalhador de processamento

`meta_offline_signed_service_gate.py` simula autenticação entre serviços com declarações JSON assinadas por **HMAC-SHA256**, usando chave diferente para cada trabalhador fictício autorizado. A declaração vincula clínica, trabalhador, ação (reservar ou inspecionar evento), referência exata de evento quando aplicável, nonce e prazos.

- A assinatura é verificada sobre os bytes exatos recebidos; campos JSON duplicados e parâmetros adicionais são rejeitados.
- Nonce consumido em transação SQLite, sem persistir a declaração nem a chave. Reenvio idêntico, credencial vencida e uso em outra clínica são recusados.
- Após autenticação e consumo do nonce, emite somente uma permissão temporária **offline** para `AuthorizedOfflineMetaPreview`; não emite token para WhatsApp e não pode enviar mensagens.
- A emissão direta de laboratório `issue_test_permit` ainda existe no objeto subjacente, e a chave HMAC é entregue por configuração privada em memória. **Portanto, esta implementação não é um serviço IAM, mTLS nem uma fronteira segura publicável.** Exige migração para identidade autenticada e gerência de segredos com KMS antes de qualquer produção.

### Janela recente de mensagem e opt-in separados

`meta_offline_contact_eligibility.py` registra, sem salvar telefone em texto claro, o **hash HMAC por clínica do contato** e o horário da última mensagem de texto/interativa recebida com assinatura verificada pela Meta e registrada na fila criptografada. Nenhum evento de status (sent/delivered/read) pode abrir a janela. Novas mensagens com timestamp válido só atualizam a janela de forma monotônica; mensagens antigas ou artificialmente futuras não a estendem.

O rascunho do menu interativo é autorizado estruturalmente apenas quando **ambas as condições** existem:

1. Janela de atendimento calculada de mensagem recebida/assinada dentro de 24 horas, nunca de um horário livremente afirmado pelo chamador.
2. Registro **separado** de opt-in válido para a mesma clínica e número; uma revogação registrada bloqueia novos rascunhos, mesmo se o contato enviou mensagem recentemente.

O método `attest_opt_in` exige declaração explícita e impressão digital SHA-256 de evidência, mas só possui um sinal de operador **fictício**, não um login real. Essa declaração **não é comprovação independente de consentimento LGPD**, nem substitui o fluxo de revogação ou os templates da Meta. O método `prepare_interactive` só devolve um objeto de **prévia** com `ready_for_automatic_send=false`. Ainda não existe validação real de cadastro/identidade do paciente, resposta automática ou disparo de mensagens.

**Testes:** 20 regressões em `test_meta_offline_signed_service_gate_20261021.py` e 24 em `test_meta_offline_contact_eligibility_20261021.py`, cobrindo assinatura, replay/concorrência, escopo, consentimento, revogação, idade da janela, status Meta e isolamento entre clínicas. GitHub Actions #298: **3.175 testes aprovados, zero falhas.**

### Bloqueios reais restantes

Antes de ativar o número já cadastrado na Meta: obter WABA ID/Phone Number ID, instalar callback HTTPS com supervisão e ACK transacional seguro, segredos geridos/rotacionados, identidade de serviço autenticada, consentimento comprovado, opt-out efetivo, armazenamento e eliminação LGPD, templates Meta, autorização de custos e testes com destinatário explicitamente autorizado. Nenhum destes componentes de laboratório, isoladamente, libera tráfego real.
