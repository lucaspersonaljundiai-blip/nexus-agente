# Trinity P0 — formulário de pré-voo e evidências do primeiro E2E

**ESTADO: NÃO AUTORIZADO / NÃO EXECUTADO.** Documento preparatório, sem contas, usuários, consentimentos, horários ou configurações efetivos. Referências: #44, #46, #47, #78, #79 e PR #91.

## A. Decisão humana antes de qualquer serviço externo

Preencher por Lucas e operador legitimado **antes** de executar Meta/Google/Render ou enviar mensagens.

| Campo | Valor a confirmar | Critério de bloqueio |
|---|---|---|
| run_id único da rodada | PENDENTE | Sem identificador único: NO-GO |
| Clínica, unidade e profissional fictícios | PENDENTE | Sem escopo aprovado: NO-GO |
| Quatro participantes e funções, inclusive médico fictício | PENDENTE | Sem autorização individual: NO-GO |
| Canal WhatsApp de teste e permissões/consentimentos | PENDENTE | Sem autorização e opt-in adequado: NO-GO |
| Google Calendar de TESTE e operador autorizado | PENDENTE | Sem conta e binding confiáveis: NO-GO |
| Data, janela de teste, fuso IANA, duração/buffers, serviço | PENDENTE | Sem aprovação de regras exatas: NO-GO |
| Operações autorizadas: inbound, oferta, confirmação, CREATE, MOVE, CANCEL, resposta ao médico | PENDENTE | Ação não expressamente liberada: proibida |
| Limites de custo, dados e rollback/reconciliação | PENDENTE | Sem limite de custo e plano seguro: NO-GO |
| Responsável humano, data e registro de aprovação | PENDENTE | Ausência de aprovação: NO-GO |

Não colocar números de telefone, tokens, dados clínicos ou identidade de pacientes em issues. A aprovação desta ficha não substitui habilitação real de OAuth/ACL nem permissões legais.

## B. Registro de evidência de uma única execução

Usar **o mesmo run_id**, o SHA realmente implantado e IDs opacos encadeados. Para cada gate G01–G10, preencher estado PASSOU/FALHOU/NÃO EXECUTADO, horário UTC, componente, evidência primária sanitizada, digest, produtor e auditor independente. Não reutilizar prova de run_id diferente nem promover teste unitário a E2E.

| Gate #47 | Evidência primária esperada | Estado inicial |
|---|---|---|
| G01 inbound | webhook autenticado + commit PG + replay idempotente | NÃO EXECUTADO |
| G02 briefing | conteúdo fictício, mínimo e vinculável à mesma solicitação | NÃO EXECUTADO |
| G03 disponibilidade | consulta Calendar de TESTE autorizada + regras administrativas aprovadas | NÃO EXECUTADO |
| G04 oferta/seleção | menu efetivamente emitido e resposta vinculada/recibos válidos | NÃO EXECUTADO |
| G05 confirmação | consentimento explícito, vigente e revalidação de slot | NÃO EXECUTADO |
| G06 CREATE | transação sem duplicidade + ID Calendar real de teste reconciliado | NÃO EXECUTADO |
| G07 respostas separadas | (a) resposta ao paciente fictício com provider_ref e recibo correlacionado; (b) atualização ao dentista fictício com prova própria de envio/recebimento e vínculo ao mesmo run_id; não usar um único recibo como prova de ambos | NÃO EXECUTADO |
| G08 alteração/cancelamento | estados antes/depois e prova de idempotência | NÃO EXECUTADO |
| G09 falhas/recovery | timeout/unknown/replay com semântica fail-closed | NÃO EXECUTADO |
| G10 segurança | autorização humana, segregação, consentimentos, privacidade e revisão | NÃO EXECUTADO |

**Regra de contabilização:** 0/10 até prova real correlacionada e revisão. Scripts offline, documentos, screenshots sem origem e ACK HTTP isolado não alteram gates.

## C. Passagem de bastão e limites

- Lucas/operador: preencher e aprovar parâmetros fictícios/contatos e cada ação externa.
- Skynet: comprovar OAuth/Meta/PG/Calendar e versão de runtime em ambiente de teste; não alterar credenciais/infra sem autorizações aplicáveis.
- Morpheus: executar cenário fictício autorizado e anexar pacote reproduzível.
- Engenheiro + Analista: revisar riscos, evidências e emitir parecer independente.
- Trinity: cruzar run_id, proveniência, hashes, autorização e matriz; não executar as frentes alheias.

**Próximo passo:** preencher exclusivamente os campos de aprovação com fontes legítimas; sem isso, continuar somente testes offline. Nenhum deploy, envio, contrato ou gasto está autorizado por este documento.
