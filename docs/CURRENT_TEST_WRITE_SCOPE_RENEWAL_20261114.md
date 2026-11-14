# Renovação limitada de WRITE e escopo — preparação administrativa

Estado: PREPARADO, NÃO EXECUTADO. Sem novo consentimento Google, token, evento ou START.

## Alvo e limites

- Somente PostgreSQL nexus_whatsapp_inbox_teste, host dpg-dbqggalbedkc73dhkn30-a; executor privado srv-dbqjc0ec6qcc73fh2mag, proprietário nexus_inbox_teste, TLS/SCRAM.
- Vínculo protegido existente de scripts/private_apply_test_read_policy.py, validado por hash e AEAD. Serviço consulta-piloto, profissional-piloto, unidade-piloto.
- Configuração aprovada pela sessão real: quatro slots fictícios de 15 minutos em 14/11/2026 às 15:15,15:30,15:45,16:00 BRT. Vigência 15:00–17:00 BRT. Esta proposta não inicia nem agenda o piloto.

## Transação administrativa a implementar e ensaiar antes da execução

1. READ COMMITTED com timeouts, locks NOWAIT; validar identidade privada, vínculo real, principal ativo e sessão real com duração suficiente. Recusar janela ativa, aprovações concorrentes ou escopo preexistente.
2. Travar e reler o head/revisão da configuração aprovada. Validar envelope e digest com _decode_approved_row; carregar source_ref, revision e digest reais. Não inventar referências de aprovação nem tratar existência de head como validação do conteúdo.
3. Travar política WRITE e credencial existentes. Decodificar ambos; comparar identidades e credential_ref, preservar consent_ref e credential_ref. Exigir enrollment e consentimento verdadeiros, paused/revoked falsos e os quatro flags atualmente falsos. Não criar consentimento ou substituir credencial.
4. Renovação solicitada: CREATE, REFRESH, CANCEL e RESCHEDULE, exclusivamente para ensaio fictício no vínculo exato. Expiração no máximo min(agora+2h, configuração.valid_until, sessão.expires_at). Recusar cobertura insuficiente. Novo registro administrativo de autorização não deve se passar por novo consentimento Google.
5. Atualizar política por CAS da revisão anterior. Exigir trigger gerar revisão estritamente maior. Inserir um único escopo encrypted operator-pilot-scope-v1, com source_ref/revision/digest reais, max_age_seconds=60, enabled=true/revoked=false e a mesma expiração limitada.
6. Uma tentativa de COMMIT. Falha ambígua exige reconciliação somente leitura, sem repetir mutações. Nova transação READ ONLY confirma AEAD, flags, revisão, TTL, vínculo e invariância de credenciais/consentimento e ACL comum.
7. Suíte nativa deve recusar principal/sessão/credencial/configuração estrangeiros ou vencidos, CAS perdido, grant excessivo, escopo concorrente e falha após COMMIT. Somente depois considerar execução conectada.

## Limites ainda presentes

Os repositórios google_write_policy_pg.py e operator_pilot_scope_pg.py são leitores. Não há emissor administrativo validado nesta etapa. A ativação temporária do aprovador de conteúdo NÃO concede autorização de escrita nem custódia do piloto. A política/escopo também não substituem autorização do supervisor, grupo verificado, aceite do profissional ou diário de operações.

A validade da configuração começa às 15:00 BRT: leituras operacionais que exigem effective_from<=agora devem recusar sua utilização antecipada. Isso não deve ser contornado alterando relógio ou fingindo janela iniciada.
