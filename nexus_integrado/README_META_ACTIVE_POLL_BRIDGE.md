# NEXUS — WhatsApp / enquete ativa: ponte offline (21/10/2026)

**Somente simulação local com dados fictícios.** Este componente não executa requisições para Meta, não envia mensagens, não reconhece agendamentos, não consome API paga de IA e **não deve receber webhooks reais**.

## Fluxo exercitado

1. O NEXUS gera um menu com `plan_interactive_menu` e sela o seu contexto com `seal_menu_context` (clínica, contato, opções e validade).
2. `OfflineMetaActivePollBridge.register_fictional_outbound` cria um vínculo **fictício** entre o token do menu ativo e um identificador `wamid` de saída. Esse método **não prova entrega**, não consulta a Meta e não deve ser usado como comprovante de envio.
3. `receive_signed_fictional_reply` valida o HMAC dos bytes originais e interpreta uma única resposta de botão ou lista em memória, sem expor o corpo em resultados ou logs.
4. Confere a clínica pelo ID do número configurado; vincula o remetente à identidade da enquete, ao `context.id` de saída e ao identificador da opção. Rejeita clique antigo, fora do prazo, não ofertado, de outro contato ou de outra clínica.
5. Na **mesma transação SQLite**, verifica a geração ativa, o vínculo com a mensagem de saída e o histórico de respostas. Registra somente **HMACs/digests**, evitando duas escolhas distintas para a mesma enquete e mantendo idempotência após reinício.
6. Retorna `requires_second_click` para uma escolha normal; isso **não** confirma consulta. Navegação retorna `refresh_menu` e não agenda nada.

O cadastro fictício de uma mensagem outbound e a ativação de uma enquete ainda não são uma transação única. A verificação transacional no clique falha fechada se houver supersessão/corrida, mas a integração distribuída com transporte real exige revisão própria.

## Proteções e limitações

- Um ID de saída só pode pertencer a uma combinação de clínica, contato e token; um mesmo token não pode ser ligado a dois IDs de saída.
- O identificador Meta de entrada também é vinculado à mesma resposta; replay alterado é recusado.
- O armazenamento é local e pseudonimizado, mas **não** possui autenticação de operador, identidade real de paciente, consentimento LGPD validado, KMS, retenção LGPD revisada, fila autenticada ou exatamente-uma-vez distribuído.
- Assinatura válida do webhook **não** comprova quem está segurando o telefone nem consentimento.
- Este módulo não comprova recebimento/aceite da Meta e **não autoriza responder HTTP 200 a um webhook real**. O contrato de pré-produção HTTP ainda permanece fechado, retornando 503 para POST.
- Não ocorre escrita no Google Agenda, cobrança por paciente, envio Meta ou contato com pessoas reais.

## Testes

Em `nexus_integrado`, executar:

```bash
python -m unittest discover -s tests -p 'test_meta_offline_active_poll_bridge_20261021.py' -v
```

Cobertura: clique legítimo, replay, mensagem desconhecida, clinic/contact mismatch, enquete substituída, colisão de ID, opção não ofertada, HMAC inválido, concorrência, hora antiga/futura, expiração, mensagem de texto, reinício, privacidade, navegação e isolamento multiclínica.

**Próximo gate real:** comprovar ID de mensagem enviada através de saída autorizada/durável e conciliação segura com a Meta; verificar consentimento, identidade e janela de atendimento; confirmar que o evento entrou em inbox criptografada com worker autenticado; só então conectar o fluxo de agendamento real com dupla confirmação e revalidação Google.


## Correlação de aceite HTTP simulado — fase adicional

O módulo `nexus_adaptacao/meta_offline_outbound_receipt.py` introduz
`OfflineMetaReceiptReconciliation` e seu registro de intenções duráveis,
local ao SQLite. Ele **não executa HTTP**.

1. `register_mock_send_intent` recebe `CloudInteractiveDraft`, o menu
   assinado, o token, o identificador de intenção, o destino e a clínica
   configurada. Exige correspondência exata entre os botões/lista da mensagem
   preparada e as opções do menu, além da janela e da assinatura do token.
2. Armazena apenas HMACs da intenção, contato, token e payload; não guarda
   números de pacientes, tokens, títulos da consulta ou texto.
3. `record_trusted_mock_acceptance` verifica uma atestação **fictícia de
   trabalhador local** (`local_worker_mac`) associada aos bytes exatos da
   resposta de teste, à clínica, à intenção e ao hash do payload preparado.
   Depois usa `inspect_meta_acceptance` para verificar formato do recibo e
   correspondência do destinatário.
4. Só então encaminha o identificador fictício aceito para
   `OfflineMetaActivePollBridge.register_fictional_outbound`. Clique
   subsequente precisa coincidir com a enquete ativa e continua sendo
   **seleção, não confirmação de agendamento**.
5. Persistência de aceite, idempotência de resposta repetida e prevenção de
   conflito de intenção/destino/identificador sobrevivem ao reinício.

**Limitação essencial:** a resposta HTTP da Graph API não carrega uma
assinatura Meta sobre os bytes de resposta; a atestação HMAC usada aqui
simula a confiança num trabalhador de transporte autorizado. Em produção,
a autenticação deve vir da requisição HTTP de saída efetivamente realizada,
da identidade do trabalhador, da trilha de intenção de envio e da resposta
capturada de modo atômico e auditável. **Não é suficiente criar esse HMAC
localmente para declarar que uma mensagem real foi enviada ou aceita.**

A atualização local de vínculo e a persistência de aceite são transações
distintas. Uma queda entre elas requer conciliação com a intenção original;
não há garantia de envio exatamente uma vez, nem worker/KMS de produção.
O legado `register_fictional_outbound` permanece um recurso de teste e
não deve ser exposto como ponto público de registro de aceites.

### Testes adicionais

```bash
cd nexus_integrado
python -m unittest discover -s tests -p 'test_meta_offline_outbound_receipt_20261021.py' -v
```

O conjunto cobre 20 condições, incluindo não haver intenção prévia, HMAC
falsificado, corpo adulterado, destinatário errado, outras clínicas/opções,
colisão de intenção ou `wamid`, duplicidade, concorrência, reinício,
expiração, rejeição de JSON malformado, privacidade e ausência de envio/cobrança.

Continuam proibidos nesta fase: credenciais reais, contato com pacientes,
ativação de webhook, HTTP 200 automático para eventos Meta, agendamento no
Google Agenda e uso de API de IA paga.


## Trabalhador outbound: controle de tentativa e recuperação (simulado)

O módulo `nexus_adaptacao/meta_offline_outbound_attempt.py`
(`OfflineMetaOutboundAttemptGate`) implementa **controle local** de quem pode
assumir uma intenção preparada, sem qualquer transporte HTTP:

1. Um `worker_id` deve estar em uma lista permitida por clínica. Esta é uma
   **lista fictícia do ambiente de teste**, não autenticação de um processo real.
2. `claim_local_attempt` só emite um lease para uma intenção já registrada
   e ainda `prepared`. O registro é exclusivo por clínica/intenção sob
   `BEGIN IMMEDIATE`, persistindo apenas HMACs da intenção, do trabalhador
   e do segredo aleatório do lease.
3. Um segundo trabalhador recebe ausência de lease; não duplica a tentativa.
   Após queda/reinício, o lease original permanece. Se vencer, a tentativa
   passa para `review_required` com razão
   `outcome_unknown_after_timeout`: **não é reenviada**.
4. `finalize_local_attempt` exige o lease completo e ainda válido. Para
   marcar `observed_acceptance`, o recibo fictício deve já constar como
   aceito no registro durável de intenções. Um resultado incerto, uma ausência
   de recibo ou lease vencido exige revisão manual.
5. Nenhum método do gate faz POST HTTP, envio Meta, cobrança, agendamento,
   retry automático ou reconhecimento de identidade de paciente.

**O gate é uma simulação e não é a fila autorizada de produção.** O método
legado `record_trusted_mock_acceptance` ainda pode ser chamado diretamente
pelos testes, e não depende deste gate. Isso é intencional enquanto os
componentes são protótipos isolados. Antes do piloto real será obrigatório
substituir essa interface por uma fronteira única e autenticada de trabalhador
de saída, com intenções imutáveis, registro dos resultados de rede, prova
auditável da resposta do fornecedor, isolamento de locatários, replay fencing
distribuído e procedimento operacional para decidir casos desconhecidos.
**Nunca** tratar timeout HTTP como certeza de que o fornecedor não recebeu a
mensagem; reenvio sem revisão pode duplicar contato ao paciente.

### Validação adicional

```bash
cd nexus_integrado
python -m unittest discover -s tests -p 'test_meta_offline_outbound_attempt_20261021.py' -v
```

20 novos casos cobrem concorrência, worker distinto, lease único,
token falsificado, expiração, ausência de intenção, resultado incerto,
registro de aceite fictício, duplicidade, persistência após reinício,
isolamento por clínica e ausência de dados em texto claro.

GitHub Actions **#317 / run 39696628205**, commit
`475a66856857012821066ece63c29b89d2856a09`:
**3.255 testes aprovados, zero falhas** (contagem de todo o ramo NEXUS,
não apenas do WhatsApp). Nenhum crédito de API de IA foi consumido.

## Trabalhador com confirmação transacional única (somente offline)

O novo módulo `nexus_adaptacao/meta_offline_fenced_receipt_worker.py`
disponibiliza `OfflineMetaFencedReceiptWorker.observe_mock_acceptance`.

Ele requer um **lease não vencido e ainda não consumido** emitido pelo
`OfflineMetaOutboundAttemptGate` para a intenção correta. Antes de tocar
o banco, verifica a correspondência do cliente fictício, clínica, número
configurado, conteúdo exato do menu, token HMAC e validade, hash do
payload, MAC fictício do trabalhador e estrutura da resposta Meta simulada.

Dentro de um único `BEGIN IMMEDIATE`, confirma o lease e a intenção
preparada, verifica se o `wamid` já foi atribuído, recusa enquete vencida
ou substituída, ativa o menu e registra a associação ao `wamid`, marca o
recibo fictício como aceito e consome definitivamente o lease. Havendo
qualquer conflito, **toda a transação falha**. Se o lease estiver vencido,
a tentativa passa a revisão manual sem aceitar o recibo ou liberar retry.

A rota nova impede que um recibo observado por ela seja confirmado fora do
controle da tentativa. Os métodos de legado
`record_trusted_mock_acceptance` e `register_fictional_outbound` **ainda
existem para os testes offline** e não são uma interface única inviolável
de produção. Esse isolamento, identidade de trabalhador e posse das
credenciais Meta deverão ser implementados antes de qualquer envio real.

A Graph API não assina seu corpo HTTP de resposta; o MAC usado aqui é
**simulado e gerado pelo teste**, portanto não comprova nenhum aceite
real da Meta nem que uma mensagem foi entregue. Não existe transporte
HTTP, automação de envio, disparo para pacientes, agendamento, cobrança,
login real, prova LGPD ou servidor de webhook nesse módulo.

O arquivo
`tests/test_meta_offline_fenced_receipt_worker_20261021.py` cobre 20
cenários novos, incluindo transação atômica, replay, worker concorrente,
credencial falsa, recibo adulterado, expiração, quarentena sem reenvio,
reinício, contexto errado, substituição da enquete, lista clicável,
ausência de texto sensível no SQLite e inexistência de método de envio.

**CI validado:** GitHub Actions #320, run `39697554193`,
commit `12bd498abb0cc8a2ebccb8781c5da38e4ed454b5`:
**3.275 testes aprovados, zero falhas**, total do projeto NEXUS.
