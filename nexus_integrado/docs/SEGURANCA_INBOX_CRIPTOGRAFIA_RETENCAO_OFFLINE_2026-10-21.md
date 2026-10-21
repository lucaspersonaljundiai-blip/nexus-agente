# NEXUS — criptografia de entrada e retenção (somente fixtures fictícias)

Data: 21/10/2026. Entrega no PR #26 `chat/nexus-six-fronts-20261021`.

## Avanço concreto sem gastos

- `nexus_adaptacao/meta_encrypted_synthetic_vault.py`: **AES-256-GCM** com nonce aleatório 96 bits por registro e dados autenticados (AAD) vinculados à clínica, hash da referência e versão da chave. A biblioteca `cryptography==50.0.2` está fixada em `requirements-security-offline.txt` e instalada pelos workflows CI.
- **Só aceita quatro rótulos estáticos de simulação** `MOCK_ONLY:...`, nunca corpo do WhatsApp, nome, exame, telefone ou texto de paciente. As referências permitidas são `mock.inbound.<32 hex>`. Não há API HTTP/Meta, token de produção, chamada Claude ou agendamento.
- Chaves AES de 32 bytes **são fornecidas em memória por clínica**, versão identificada na linha persistida (teste de leitura após rotação); nenhuma chave é gravada no SQLite. Hash estável HMAC das referências usa um segredo de índice independente, para que a identidade de deduplicação sobreviva à troca da chave AES. Não aceitar chave desconhecida nem conteúdo incompatível da mesma referência.
- Testes verificam retorno criptografado, violação de integridade do nonce/ciphertext, troca de ciphertext entre clínicas, concorrência, alteração de referência, versão/chave perdida, expiração, replay e falha transacional.
- Operação de descarte `purge_expired_mock` requer atestação upstream (não é autenticação real), elimina em lotes limitados apenas itens **expirados de uma clínica**, sem apagar outras clínicas ou registros ainda válidos. `PRAGMA secure_delete=ON` reduz rastros em páginas SQLite; **não garante eliminação em WAL, backup, snapshot, logs ou replicação**.
- Evidência de 21/10/2026: commit `359c43f6fd6d39e3d73b3903492e2b32a9962bbc`, GitHub Actions https://github.com/lucaspersonaljundiai-blip/nexus-agente/actions/runs/39655537304, **2.715 testes aprovados / 101 módulos**.

## PROIBIÇÕES E GATES ANTES DE PRODUÇÃO

**A existência de AES-GCM não torna o NEXUS apto a guardar pacientes reais.** O módulo é um exercício de segurança separado da fila do Meta e só aceita rótulos estáticos fictícios.

1. Confirmar autorização jurídica/operacional para dados pessoais e sensíveis: LGPD, base legal, papéis controlador/operador, transparência, contratos, minimização, prazo de guarda, direito dos titulares e auditoria.
2. Definir KMS externo/gerenciador de segredos real, criptografia de backups e rotação, revogação, envelope encryption e estratégia de desastre. Não enviar chaves de produção por chat, arquivo, screenshots, PR, logs ou GitHub Actions.
3. Criar uma fila de **entrada Meta REAL separada**, com HTTPS, HMAC sobre bytes crus, controle estrito por clínica e phone_number_id, persistência durável criptografada, reconhecimento idempotente por mensagem (não por lote), métricas, retenção e recuperação. Nunca emitir 200 de webhook real antes de persistência validada.
4. Autenticar trabalhadores e profissionais usando identidade verificável/MFA, escopo por clínica e autorização de leitura e execução. Nenhum método booleano em teste constitui login.
5. Isolar ambiente de homologação, usar mensagens de teste aprovadas e verificar restauração de backup, comportamento sob falhas parciais e observabilidade. Revalidar tudo em auditoria externa antes de pacientes reais.
6. A integração Google ainda requer **OAuth web próprio no backend**. Credenciais do conector do ChatGPT não dão autorização à aplicação NEXUS; `calendar.events.readonly` não isola automaticamente o calendário NEXUS—TESTES de outros calendários da conta, sendo obrigatória allowlist por clínica, profissional e unidade em cada leitura.
7. Claude: jamais fazer chamada paga de desenvolvimento sem informar finalidade, estimativa e pedir autorização do proprietário antes. Nenhum crédito foi usado nesta entrega.

## Separação entre desenvolvimento e demonstração

A PR #26 permanece rascunho de desenvolvimento offline. Não houve mudança no serviço público `nexus-demo-sandbox` do Render, nem no Google Agenda, Meta/WhatsApp oficial, cobrança ou pacientes. Regras comerciais e briefing do NEXUS continuam: contrato **por clínica** + faixa de pacientes únicos atendidos; briefing do profissional exclusivamente motivo, primeira/retorno, exames/quais.

Fontes técnicas: https://cryptography.io/en/stable/hazmat/primitives/aead/ e https://developers.google.com/identity/protocols/oauth2/web-server
